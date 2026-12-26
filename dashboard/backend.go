package main

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httputil"
	"net/url"
	"strings"
	"sync"
	"time"
)

// Backend proxies /api/* to the Python game server and streams its state to the hub.
type Backend struct {
	target *url.URL
	hub    *Hub
	client *http.Client
	kick   chan struct{}
	proxy  *httputil.ReverseProxy

	mu            sync.Mutex
	startingUntil time.Time
}

// MarkStarting tells the UI the game server is being launched (friendlier than "offline").
func (b *Backend) MarkStarting(d time.Duration) {
	b.mu.Lock()
	b.startingUntil = time.Now().Add(d)
	b.mu.Unlock()
}

func NewBackend(target *url.URL, hub *Hub) *Backend {
	b := &Backend{
		target: target,
		hub:    hub,
		client: &http.Client{Timeout: 2 * time.Second},
		kick:   make(chan struct{}, 1),
	}
	b.proxy = httputil.NewSingleHostReverseProxy(target)
	b.proxy.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		writeJSON(w, http.StatusBadGateway, map[string]any{
			"ok":      false,
			"error":   "backend_unreachable",
			"message": "Game server is offline — start it with: make server",
		})
	}
	// After any state-changing call, poll immediately so every tab updates at once.
	b.proxy.ModifyResponse = func(resp *http.Response) error {
		if resp.Request.Method != http.MethodGet {
			b.Kick()
		}
		return nil
	}
	return b
}

func (b *Backend) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	b.proxy.ServeHTTP(w, r)
}

// Kick requests an immediate state poll (non-blocking).
func (b *Backend) Kick() {
	select {
	case b.kick <- struct{}{}:
	default:
	}
}

// Run polls the game server and publishes "game" and "backend" events.
func (b *Backend) Run(interval time.Duration, stop <-chan struct{}) {
	t := time.NewTicker(interval)
	defer t.Stop()
	b.publishStatus(false, "connecting")
	for {
		// The hub drops identical payloads, so publishing every tick is cheap.
		state, err := b.fetchState()
		if err != nil {
			b.publishStatus(false, err.Error())
		} else {
			b.publishStatus(true, "")
			b.hub.Publish("game", state)
		}
		select {
		case <-stop:
			return
		case <-t.C:
		case <-b.kick:
			time.Sleep(30 * time.Millisecond) // let the server apply the change
		}
	}
}

func (b *Backend) fetchState() ([]byte, error) {
	resp, err := b.client.Get(b.target.String() + "/api/state")
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
	if err != nil {
		return nil, err
	}
	if resp.StatusCode != http.StatusOK {
		return nil, &httpError{resp.StatusCode}
	}
	if !json.Valid(body) {
		return nil, &httpError{-1}
	}
	return body, nil
}

func (b *Backend) publishStatus(up bool, detail string) {
	b.mu.Lock()
	starting := !up && time.Now().Before(b.startingUntil)
	if up {
		b.startingUntil = time.Time{}
	}
	b.mu.Unlock()
	switch {
	case starting:
		detail = "starting"
	case strings.Contains(detail, "connection refused"):
		detail = "Nothing is listening on " + b.target.Host + " yet."
	case strings.Contains(detail, "Client.Timeout"), strings.Contains(detail, "deadline exceeded"):
		detail = "The game server at " + b.target.Host + " is not responding."
	}
	msg, _ := json.Marshal(map[string]any{"up": up, "url": b.target.String(), "detail": shortErr(detail)})
	b.hub.Publish("backend", msg)
}

type httpError struct{ code int }

func (e *httpError) Error() string {
	if e.code < 0 {
		return "invalid JSON from game server"
	}
	return "game server returned HTTP " + http.StatusText(e.code)
}

func shortErr(s string) string {
	if len(s) > 160 {
		return s[:160] + "…"
	}
	return s
}
