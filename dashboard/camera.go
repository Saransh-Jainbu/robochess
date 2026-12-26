package main

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"time"
)

// Camera watches the directory where tm_camera_server saves wrist-camera frames.
type Camera struct {
	dir string
	hub *Hub
}

var cameraNames = []string{"latest.jpg", "latest.png", "latest.bmp"}

func NewCamera(dir string, hub *Hub) *Camera { return &Camera{dir: dir, hub: hub} }

func (c *Camera) latest() (string, os.FileInfo) {
	var best string
	var bestInfo os.FileInfo
	for _, n := range cameraNames {
		p := filepath.Join(c.dir, n)
		if fi, err := os.Stat(p); err == nil && fi.Mode().IsRegular() {
			if bestInfo == nil || fi.ModTime().After(bestInfo.ModTime()) {
				best, bestInfo = p, fi
			}
		}
	}
	return best, bestInfo
}

// Run publishes a "camera" event whenever a new frame lands.
func (c *Camera) Run(stop <-chan struct{}) {
	t := time.NewTicker(time.Second)
	defer t.Stop()
	for {
		_, fi := c.latest()
		msg := map[string]any{"available": fi != nil, "dir": c.dir}
		if fi != nil {
			ms := fi.ModTime().UnixMilli()
			msg["updated_ms"] = ms
			msg["bytes"] = fi.Size()
			msg["url"] = "/camera/latest?v=" + time.UnixMilli(ms).Format("150405.000")
		}
		b, _ := json.Marshal(msg)
		c.hub.Publish("camera", b)
		select {
		case <-stop:
			return
		case <-t.C:
		}
	}
}

// ServeHTTP serves the newest frame.
func (c *Camera) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	p, fi := c.latest()
	if fi == nil {
		http.Error(w, "no camera frame yet", http.StatusNotFound)
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	http.ServeFile(w, r, p)
}
