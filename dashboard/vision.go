package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httputil"
	"net/url"
	"strings"
	"time"
)

// Vision proxies /vision/* to the Python vision node and streams its status to the hub.
type Vision struct {
	target *url.URL
	hub    *Hub
	proxy  *httputil.ReverseProxy
	client *http.Client
}

func NewVision(target *url.URL, hub *Hub) *Vision {
	v := &Vision{target: target, hub: hub, client: &http.Client{Timeout: 1500 * time.Millisecond}}
	v.proxy = httputil.NewSingleHostReverseProxy(target)
	v.proxy.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		writeJSON(w, http.StatusBadGateway, map[string]any{"ok": false, "message": "Vision is not running"})
	}
	return v
}

func (v *Vision) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	r2 := r.Clone(r.Context())
	r2.URL.Path = strings.TrimPrefix(r.URL.Path, "/vision")
	if r2.URL.Path == "" {
		r2.URL.Path = "/"
	}
	r2.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	v.proxy.ServeHTTP(w, r2)
}

// Run publishes "vision" events: the node's /status, or {"up": false}.
func (v *Vision) Run(stop <-chan struct{}) {
	t := time.NewTicker(300 * time.Millisecond)
	defer t.Stop()
	for {
		v.hub.Publish("vision", v.fetch())
		select {
		case <-stop:
			return
		case <-t.C:
		}
	}
}

func (v *Vision) fetch() []byte {
	off, _ := json.Marshal(map[string]any{"up": false})
	resp, err := v.client.Get(v.target.String() + "/status")
	if err != nil {
		return off
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	if err != nil || resp.StatusCode != http.StatusOK {
		return off
	}
	var m map[string]any
	if json.Unmarshal(body, &m) != nil {
		return off
	}
	m["up"] = true
	out, _ := json.Marshal(m)
	return out
}
