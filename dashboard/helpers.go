package main

import (
	"fmt"
	"log"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"time"
)

// realArm reports whether -robot names a real arm that the game server should drive.
func realArm(robot string, simArm bool) bool {
	return robot != "" && robot != "sim" && !simArm
}

// StartRobotHelpers starts what the real arm needs besides the game server:
// the Techman ROS 2 driver and the camera receiver (like `make camera`).
// Each one is skipped if it already runs. They are stopped with the app.
func StartRobotHelpers(repo, robotIP string) []*GameServer {
	var out []*GameServer
	rosEnv := `source /opt/ros/humble/setup.bash && source "$1/ros2_ws/install/setup.bash" && `

	if exec.Command("pgrep", "-x", "tm_driver").Run() == nil {
		log.Printf("  tm-driver: already running")
	} else if g, err := startBash(repo, "tm-driver",
		rosEnv+`cd "$1/ros2_ws" && exec ros2 launch robochess tm_driver.launch.py robot_ip:="$2"`, robotIP); err != nil {
		log.Printf("  tm-driver: %v", err)
	} else {
		out = append(out, g)
	}

	if c, err := net.DialTimeout("tcp", "127.0.0.1:6189", 300*time.Millisecond); err == nil {
		c.Close()
		log.Printf("  tm-camera: already running")
	} else if g, err := startBash(repo, "tm-camera",
		rosEnv+`cd "$1/ros2_ws/src/robochess" && exec python3 -m robochess.tm_camera_server`, robotIP); err != nil {
		log.Printf("  tm-camera: %v", err)
	} else {
		out = append(out, g)
	}
	return out
}

// startBash runs `bash -c script bash repo arg` with output in the cache log dir.
func startBash(repo, name, script, arg string) (*GameServer, error) {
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
	cmd := exec.Command("bash", "-c", script, "bash", repo, arg)
	cmd.Env = append(os.Environ(), "PYTHONUNBUFFERED=1")
	cmd.Stdout, cmd.Stderr = logFile, logFile
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true, Pdeathsig: syscall.SIGTERM}
	if err := cmd.Start(); err != nil {
		logFile.Close()
		return nil, fmt.Errorf("starting %s: %w", name, err)
	}
	log.Printf("  %s: started (pid %d), log %s", name, cmd.Process.Pid, logPath)
	go func() { _ = cmd.Wait(); logFile.Close() }()
	return &GameServer{cmd: cmd, LogPath: logPath}, nil
}
