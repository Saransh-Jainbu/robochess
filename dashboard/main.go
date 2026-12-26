// RoboChess dashboard: the laptop-side app to play, and to watch the robot.
//
//	make app && ./robochess                     # desktop app: native window, starts the game server
//	go run .                                    # browser version: http://localhost:8088
//	go run . -robot <robot-ip>                # + live arm telemetry from the TM5
//	go run . -robot sim -open                   # + simulated telemetry (no arm needed)
//
// The Go app serves the UI (embedded, single binary), proxies /api/* to the
// Python game server, and pushes live updates to the browser over /events:
//
//	game     game state from the Python server (polled, deduplicated)
//	backend  whether the game server is reachable
//	robot    TM5 telemetry read directly from the Ethernet Slave (port 5891)
//	camera   newest wrist-camera frame saved by tm_camera_server
package main

import (
	"embed"
	"encoding/json"
	"flag"
	"io/fs"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"sync"
	"syscall"
	"time"
)

//go:embed web
var webFS embed.FS

func main() {
	listen := flag.String("listen", "127.0.0.1:8088", "address to serve the dashboard on")
	backendURL := flag.String("backend", "http://127.0.0.1:8765", "RoboChess Python game server URL")
	robot := flag.String("robot", "", `TM5 IP for live telemetry (port 5891), "sim" for a simulator, empty to disable`)
	captures := flag.String("captures", "", "directory where tm_camera_server saves wrist-camera frames (default <repo>/captures)")
	open := flag.Bool("open", false, "open the dashboard in the default browser")
	dev := flag.Bool("dev", false, "serve web/ from disk instead of the embedded copy (edit UI without rebuilding)")
	window := flag.Bool("window", appBuild, "open the native RoboChess window (app build only)")
	startServer := flag.Bool("start-server", appBuild, "start the Python game server if it isn't running, stop it on exit")
	simArm := flag.Bool("sim-arm", false, "with -robot <ip>: keep the game server's arm simulated (default: drive the real arm)")
	serverArgs := flag.String("server-args", "", `extra arguments for the game server, e.g. "--skill 5"`)
	repoFlag := flag.String("repo", "", "path to the robochess repository (auto-detected)")
	visionURL := flag.String("vision", "http://127.0.0.1:8770", "RoboChess vision node URL")
	camera := flag.String("camera", "", `start the vision node with this camera: "sim", "0", "/dev/video2", "tm" (empty = don't start)`)
	flag.Parse()

	target, err := url.Parse(*backendURL)
	if err != nil || target.Host == "" {
		log.Fatalf("bad -backend %q", *backendURL)
	}
	repo, repoErr := findRepo(*repoFlag)
	capDir := *captures
	if capDir == "" {
		if repoErr == nil {
			capDir = filepath.Join(repo, "captures")
		} else {
			capDir = "../captures"
		}
	}
	capDir, _ = filepath.Abs(capDir)
	addr := "http://" + *listen

	// One app at a time: if a dashboard already answers on this address, just show it.
	ln, err := net.Listen("tcp", *listen)
	if err != nil {
		if *window && dashboardUp(addr) {
			log.Printf("RoboChess is already running at %s — opening a window to it", addr)
			if err := runWindow(addr, 1400, 900); err != nil {
				log.Fatal(err)
			}
			return
		}
		log.Fatalf("cannot listen on %s: %v", *listen, err)
	}

	hub := NewHub()
	backend := NewBackend(target, hub)
	telemetry := NewTelemetry(*robot, hub)
	cameraFiles := NewCamera(capDir, hub)

	vTarget, err := url.Parse(*visionURL)
	if err != nil || vTarget.Host == "" {
		log.Fatalf("bad -vision %q", *visionURL)
	}
	vision := NewVision(vTarget, hub)

	var game, visionProc *GameServer
	var helpers []*GameServer
	if *startServer {
		if repoErr == nil && realArm(*robot, *simArm) {
			helpers = StartRobotHelpers(repo, *robot) // tm_driver + camera receiver, before the server needs them
			if len(helpers) > 0 {
				time.Sleep(3 * time.Second)
			}
		}
		if repoErr != nil {
			log.Printf("  game server: not started — %v", repoErr)
		} else if game, err = StartGameServer(repo, target.String(), gameServerArgs(*serverArgs, *robot, *simArm)); err != nil {
			log.Printf("  game server: %v", err)
		} else if game != nil {
			backend.MarkStarting(20 * time.Second)
		}
	}

	if *camera != "" {
		if repoErr != nil {
			log.Printf("  vision: not started — %v", repoErr)
		} else if visionProc, err = StartVision(repo, vTarget.String(), target.String(), *camera); err != nil {
			log.Printf("  vision: %v", err)
		}
	}

	stop := make(chan struct{})
	go vision.Run(stop)
	go backend.Run(250*time.Millisecond, stop)
	go telemetry.Run(stop)
	go cameraFiles.Run(stop)

	mux := http.NewServeMux()
	mux.Handle("/api/", backend)
	mux.Handle("/events", hub)
	mux.Handle("/camera/latest", cameraFiles)
	mux.Handle("/vision/", vision)
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, r *http.Request) {
		var be map[string]any
		_ = json.Unmarshal(hub.Last("backend"), &be)
		rs := telemetry.snapshot()
		writeJSON(w, http.StatusOK, map[string]any{
			"dashboard": "ok", "backend": be, "robot": rs.Status, "clients": hub.ClientCount(), "dropped": hub.Dropped(),
		})
	})
	var static http.FileSystem
	if *dev {
		static = http.Dir("web")
		log.Printf("  dev mode:    serving ./web from disk")
	} else {
		sub, _ := fs.Sub(webFS, "web")
		static = http.FS(sub)
	}
	mux.Handle("/", noCache(http.FileServer(static)))

	srv := &http.Server{Handler: logRequests(mux), ReadHeaderTimeout: 5 * time.Second}
	log.Printf("RoboChess dashboard on %s", addr)
	log.Printf("  game server: %s", target)
	log.Printf("  telemetry:   %s", map[bool]string{true: "disabled (use -robot <ip> or -robot sim)", false: *robot}[*robot == ""])
	log.Printf("  captures:    %s", capDir)
	log.Printf("  vision:      %s%s", vTarget, map[bool]string{true: " (camera " + *camera + ")", false: ""}[*camera != ""])

	var once sync.Once
	shutdown := func() {
		once.Do(func() {
			close(stop)
			srv.Close()
			visionProc.Stop()
			game.Stop()
			for _, h := range helpers {
				h.Stop()
			}
		})
	}
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM, syscall.SIGHUP)
	go func() { <-sig; shutdown(); os.Exit(0) }()

	if *window {
		go func() {
			if err := srv.Serve(ln); err != nil && err != http.ErrServerClosed {
				log.Print(err)
			}
		}()
		err := runWindow(addr, 1400, 900) // blocks until the window is closed
		shutdown()
		if err != nil {
			log.Fatal(err)
		}
		return
	}
	if *open {
		go openBrowser(addr)
	}
	if err := srv.Serve(ln); err != nil && err != http.ErrServerClosed {
		shutdown()
		log.Fatal(err)
	}
	shutdown()
}

func dashboardUp(addr string) bool {
	c := http.Client{Timeout: 700 * time.Millisecond}
	resp, err := c.Get(addr + "/healthz")
	if err != nil {
		return false
	}
	resp.Body.Close()
	return resp.StatusCode == http.StatusOK
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

// noCache keeps browsers from serving a stale UI after the binary is rebuilt.
func noCache(h http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Cache-Control", "no-cache")
		h.ServeHTTP(w, r)
	})
}

// logRequests logs only state-changing calls, not streaming or polling.
func logRequests(h http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			log.Printf("%s %s", r.Method, r.URL.Path)
		}
		h.ServeHTTP(w, r)
	})
}

func openBrowser(u string) {
	time.Sleep(300 * time.Millisecond)
	var cmd *exec.Cmd
	switch runtime.GOOS {
	case "darwin":
		cmd = exec.Command("open", u)
	case "windows":
		cmd = exec.Command("rundll32", "url.dll,FileProtocolHandler", u)
	default:
		cmd = exec.Command("xdg-open", u)
	}
	_ = cmd.Start()
}
