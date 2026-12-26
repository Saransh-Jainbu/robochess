package main

import (
	"bytes"
	"fmt"
	"net/http"
	"sync"
	"time"
)

// Hub fans out named events to every connected browser over Server-Sent Events.
// It remembers the latest payload per event name so a new tab renders at once.
type Hub struct {
	mu      sync.Mutex
	clients map[chan []byte]struct{}
	last    map[string][]byte
	order   []string
	dropped int
}

func NewHub() *Hub {
	return &Hub{clients: map[chan []byte]struct{}{}, last: map[string][]byte{}}
}

// Publish sends data under the event name. Identical consecutive payloads are
// dropped, so pollers can publish blindly without flooding the browser.
func (h *Hub) Publish(event string, data []byte) {
	h.mu.Lock()
	defer h.mu.Unlock()
	if prev, ok := h.last[event]; ok && bytes.Equal(prev, data) {
		return
	}
	if _, ok := h.last[event]; !ok {
		h.order = append(h.order, event)
	}
	h.last[event] = append([]byte(nil), data...)
	frame := sseFrame(event, data)
	for c := range h.clients {
		select {
		case c <- frame:
		default: // slow client: drop this frame, it will get the next one
			h.dropped++
		}
	}
}

// Last returns the most recent payload for event (nil if none yet).
func (h *Hub) Last(event string) []byte {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.last[event]
}

func (h *Hub) subscribe() (chan []byte, [][]byte) {
	h.mu.Lock()
	defer h.mu.Unlock()
	c := make(chan []byte, 32)
	h.clients[c] = struct{}{}
	snapshot := make([][]byte, 0, len(h.order))
	for _, ev := range h.order {
		snapshot = append(snapshot, sseFrame(ev, h.last[ev]))
	}
	return c, snapshot
}

func (h *Hub) unsubscribe(c chan []byte) {
	h.mu.Lock()
	defer h.mu.Unlock()
	delete(h.clients, c)
}

// ClientCount is used by tests and the health endpoint.
func (h *Hub) ClientCount() int {
	h.mu.Lock()
	defer h.mu.Unlock()
	return len(h.clients)
}

func sseFrame(event string, data []byte) []byte {
	var b bytes.Buffer
	fmt.Fprintf(&b, "event: %s\n", event)
	for _, line := range bytes.Split(data, []byte("\n")) {
		b.WriteString("data: ")
		b.Write(line)
		b.WriteByte('\n')
	}
	b.WriteByte('\n')
	return b.Bytes()
}

// ServeHTTP implements the /events endpoint.
func (h *Hub) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	flusher, ok := w.(http.Flusher)
	if !ok {
		http.Error(w, "streaming unsupported", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("Connection", "keep-alive")
	w.Header().Set("X-Accel-Buffering", "no")

	c, snapshot := h.subscribe()
	defer h.unsubscribe(c)

	fmt.Fprint(w, "retry: 1500\n\n")
	for _, f := range snapshot {
		w.Write(f)
	}
	flusher.Flush()

	heartbeat := time.NewTicker(15 * time.Second)
	defer heartbeat.Stop()
	for {
		select {
		case <-r.Context().Done():
			return
		case f := <-c:
			if _, err := w.Write(f); err != nil {
				return
			}
			flusher.Flush()
		case <-heartbeat.C:
			if _, err := fmt.Fprint(w, ": ping\n\n"); err != nil {
				return
			}
			flusher.Flush()
		}
	}
}

func (h *Hub) Dropped() int {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.dropped
}
