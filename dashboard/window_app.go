//go:build app

package main

import (
	"os"
	"runtime"
	"strings"

	webview "github.com/webview/webview_go"
)

// appBuild is true when compiled with `-tags app` (native window via WebKitGTK).
const appBuild = true

func init() {
	// GTK requires the UI to run on the process's main OS thread.
	runtime.LockOSThread()
}

// runWindow opens the native RoboChess window and blocks until it is closed.
func runWindow(url string, width, height int) error {
	sanitizeSnapEnv()
	w := webview.New(false)
	defer w.Destroy()
	w.SetTitle("RoboChess")
	w.SetSize(width, height, webview.HintNone)
	w.Navigate(url)
	w.Run()
	return nil
}

// sanitizeSnapEnv removes GTK settings leaked by a Snap parent (e.g. a terminal inside the
// VS Code snap). Those point GTK at the snap's own schemas/modules and make it abort with
// "Settings schema ... does not contain a key named 'antialiasing'".
func sanitizeSnapEnv() {
	if os.Getenv("SNAP") == "" || strings.HasPrefix(exePath(), "/snap/") {
		return
	}
	for _, k := range []string{"GSETTINGS_SCHEMA_DIR", "GTK_PATH", "GTK_EXE_PREFIX", "GTK_IM_MODULE_FILE",
		"GIO_MODULE_DIR", "GDK_PIXBUF_MODULE_FILE", "GDK_PIXBUF_MODULEDIR", "GDK_BACKEND"} {
		os.Unsetenv(k)
	}
	if orig := os.Getenv("XDG_DATA_DIRS_VSCODE_SNAP_ORIG"); orig != "" {
		os.Setenv("XDG_DATA_DIRS", orig)
	} else if dirs := os.Getenv("XDG_DATA_DIRS"); dirs != "" {
		var keep []string
		for _, d := range strings.Split(dirs, ":") {
			if !strings.Contains(d, "/snap/") {
				keep = append(keep, d)
			}
		}
		os.Setenv("XDG_DATA_DIRS", strings.Join(keep, ":"))
	}
}

func exePath() string {
	p, _ := os.Executable()
	return p
}
