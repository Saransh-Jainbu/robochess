package main

import (
	"errors"
	"fmt"
	"log"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

// findRepo locates the robochess repository (the folder containing ros2_ws/src/robochess),
// searching upwards from the executable and from the working directory.
func findRepo(hint string) (string, error) {
	var starts []string
	if hint != "" {
		starts = append(starts, hint)
	}
	if exe, err := os.Executable(); err == nil {
		if real, err := filepath.EvalSymlinks(exe); err == nil {
			exe = real
		}
		starts = append(starts, filepath.Dir(exe))
	}
	if wd, err := os.Getwd(); err == nil {
		starts = append(starts, wd)
	}
	for _, s := range starts {
		dir, _ := filepath.Abs(s)
		for i := 0; i < 6 && dir != "/"; i++ {
			if fi, err := os.Stat(filepath.Join(dir, "ros2_ws", "src", "robochess", "robochess", "server.py")); err == nil && !fi.IsDir() {
				return dir, nil
			}
			dir = filepath.Dir(dir)
		}
	}
	return "", errors.New("could not find the robochess repository (use -repo <path>)")
}

// GameServer runs a Python service (`python3 -m robochess.<module>`) as a child of the desktop app.
type GameServer struct {
	cmd     *exec.Cmd
	LogPath string
}

func serviceUp(url string) bool {
	c := http.Client{Timeout: 700 * time.Millisecond}
	resp, err := c.Get(url)
	if err != nil {
		return false
	}
	resp.Body.Close()
	return resp.StatusCode == http.StatusOK
}

// StartGameServer launches the Python game server unless one is already answering at base.
func StartGameServer(repo, base string, extraArgs []string) (*GameServer, error) {
	return StartPython(repo, "server", base+"/api/state", "game-server", extraArgs)
}

// StartVision launches the vision node for the given camera ("sim", "0", "/dev/video2", ...).
func StartVision(repo, base, gameBase, camera string) (*GameServer, error) {
	u, _ := url.Parse(base)
	args := []string{"--camera", camera, "--game", gameBase, "--port", u.Port()}
	return StartPython(repo, "vision_node", base+"/status", "vision", args)
}

// StartPython runs `python3 -m robochess.<module> args...` unless healthURL already answers.
func StartPython(repo, module, healthURL, name string, extraArgs []string) (*GameServer, error) {
	if serviceUp(healthURL) {
		log.Printf("  %s: already running", name)
		return nil, nil
	}
	cacheDir, err := os.UserCacheDir()
	if err != nil {
		cacheDir = os.TempDir()
	}
	logDir := filepath.Join(cacheDir, "robochess")
	_ = os.MkdirAll(logDir, 0o755)
	logPath := filepath.Join(logDir, name+".log")
	logFile, err := os.Create(logPath)
	if err != nil {
		return nil, err
	}

	args := append([]string{"-m", "robochess." + module}, extraArgs...)
	cmd := exec.Command("python3", args...)
	if module == "server" && hasArg(extraArgs, "--real-arm") {
		// The real arm talks to the TM driver through ROS 2: load it first (as `make server-real` does).
		script := `source /opt/ros/humble/setup.bash && source "$1/ros2_ws/install/setup.bash" && shift && exec python3 "$@"`
		cmd = exec.Command("bash", append([]string{"-c", script, "bash", repo}, args...)...)
	}
	cmd.Dir = filepath.Join(repo, "ros2_ws", "src", "robochess")
	cmd.Env = append(os.Environ(), "PATH="+os.Getenv("PATH")+":/usr/games", "PYTHONUNBUFFERED=1")
	cmd.Stdout, cmd.Stderr = logFile, logFile
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true, Pdeathsig: syscall.SIGTERM}
	if err := cmd.Start(); err != nil {
		logFile.Close()
		return nil, fmt.Errorf("starting %s: %w", name, err)
	}
	log.Printf("  %s: started (pid %d), log %s", name, cmd.Process.Pid, logPath)
	gs := &GameServer{cmd: cmd, LogPath: logPath}
	go func() { _ = cmd.Wait(); logFile.Close() }()
	return gs, nil
}

// Stop terminates the game server and its children (e.g. Stockfish).
func (g *GameServer) Stop() {
	if g == nil || g.cmd == nil || g.cmd.Process == nil {
		return
	}
	pgid := g.cmd.Process.Pid
	_ = syscall.Kill(-pgid, syscall.SIGTERM)
	done := make(chan struct{})
	go func() {
		for i := 0; i < 30; i++ {
			if err := syscall.Kill(pgid, 0); err != nil {
				break
			}
			time.Sleep(100 * time.Millisecond)
		}
		close(done)
	}()
	select {
	case <-done:
	case <-time.After(3 * time.Second):
		_ = syscall.Kill(-pgid, syscall.SIGKILL)
	}
	log.Printf("%s stopped", filepath.Base(strings.TrimSuffix(g.LogPath, ".log")))
}

// splitArgs splits a simple space-separated flag string ("--skill 5 --arm-step 0").
func splitArgs(s string) []string {
	return strings.Fields(s)
}

// gameServerArgs adds --real-arm when -robot names a real arm (an IP, not "" or "sim"),
// unless -sim-arm was given or the caller already chose with -server-args.
func gameServerArgs(extra, robot string, simArm bool) []string {
	args := splitArgs(extra)
	if robot == "" || robot == "sim" || simArm {
		return args
	}
	for _, a := range args {
		if a == "--real-arm" {
			return args
		}
	}
	return append(args, "--real-arm")
}

func hasArg(args []string, want string) bool {
	for _, a := range args {
		if a == want {
			return true
		}
	}
	return false
}
