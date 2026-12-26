package main

import (
	"bufio"
	"bytes"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net"
	"strconv"
	"sync"
	"time"
)

// RobotState is what the dashboard shows about the arm. Angles in degrees, positions in mm.
type RobotState struct {
	Status         string    `json:"status"` // disabled | connecting | live | stale | offline | sim
	Source         string    `json:"source"`
	Detail         string    `json:"detail,omitempty"`
	UpdatedMs      int64     `json:"updated_ms"`
	Link           bool      `json:"link"`
	Error          bool      `json:"error"`
	ErrorCode      int64     `json:"error_code"`
	EStop          bool      `json:"estop"`
	ProjectRunning bool      `json:"project_running"`
	ProjectPaused  bool      `json:"project_paused"`
	Mode           string    `json:"mode"` // auto | manual | unknown
	SpeedPct       int64     `json:"speed_pct"`
	Joints         []float64 `json:"joints"`
	TCP            []float64 `json:"tcp"`
	Flange         []float64 `json:"flange"`
	GripperClosed  bool      `json:"gripper_closed"`
	EndDO          []int     `json:"end_do"`
	EndDI          []int     `json:"end_di"`
	EndAI0         float64   `json:"end_ai0"`
	RateHz         float64   `json:"rate_hz"`
	Frames         uint64    `json:"frames"`
	ChecksumErrors uint64    `json:"checksum_errors"`
	Simulated      bool      `json:"simulated"`
}

type KeyValue struct {
	Key   string
	Value []byte
}

// ---------- TM Ethernet Slave frame parsing ----------
//
// Frame: $TMSVR,<len>,<id>,<mode>,<payload>,*<checksum>\r\n
// <len> counts the bytes of "<id>,<mode>,<payload>". Mode 1 = binary payload:
// repeated [uint16 nameLen][name][uint16 dataLen][data], little-endian.

var errIncomplete = errors.New("incomplete frame")

type tmFrame struct {
	ID         string
	Mode       string
	Payload    []byte
	ChecksumOK bool
}

// nextFrame finds the first complete $TMSVR frame in buf. It returns the frame
// and how many bytes were consumed, or errIncomplete if more data is needed.
func nextFrame(buf []byte) (tmFrame, int, error) {
	start := bytes.Index(buf, []byte("$TMSVR,"))
	if start < 0 {
		// keep a short tail in case the marker is split across reads
		keep := len(buf) - 6
		if keep < 0 {
			keep = 0
		}
		return tmFrame{}, keep, errIncomplete
	}
	p := start + len("$TMSVR,")
	comma := bytes.IndexByte(buf[p:], ',')
	if comma < 0 {
		return tmFrame{}, start, errIncomplete
	}
	n, err := strconv.Atoi(string(buf[p : p+comma]))
	if err != nil || n <= 0 || n > 1<<20 {
		return tmFrame{}, start + 1, fmt.Errorf("bad length field")
	}
	dataStart := p + comma + 1
	dataEnd := dataStart + n
	// trailer: ",*XX\r\n"
	if len(buf) < dataEnd+6 {
		return tmFrame{}, start, errIncomplete
	}
	if !isTrailer(buf[dataEnd:]) {
		// Tolerate a length field that is off by a few bytes (firmware differences):
		// look for the ",*XX\r\n" trailer close to where it should be.
		found := -1
		for d := 1; d <= 8 && found < 0; d++ {
			for _, cand := range []int{dataEnd - d, dataEnd + d} {
				if cand > dataStart && cand+6 <= len(buf) && isTrailer(buf[cand:]) {
					found = cand
					break
				}
			}
		}
		if found < 0 {
			if len(buf) < dataEnd+14 {
				return tmFrame{}, start, errIncomplete
			}
			return tmFrame{}, start + 1, fmt.Errorf("bad frame trailer")
		}
		dataEnd = found
	}
	data := buf[dataStart:dataEnd]
	parts := bytes.SplitN(data, []byte(","), 3)
	if len(parts) != 3 {
		return tmFrame{}, dataEnd + 6, fmt.Errorf("bad frame body")
	}
	var cs byte
	for _, c := range buf[start+1 : dataEnd+1] { // between '$' and '*'
		cs ^= c
	}
	want, _ := strconv.ParseUint(string(buf[dataEnd+2:dataEnd+4]), 16, 8)
	f := tmFrame{ID: string(parts[0]), Mode: string(parts[1]), Payload: parts[2], ChecksumOK: byte(want) == cs}
	return f, dataEnd + 6, nil
}

func isTrailer(b []byte) bool {
	return len(b) >= 6 && b[0] == ',' && b[1] == '*' && isHex(b[2]) && isHex(b[3]) && b[4] == '\r' && b[5] == '\n'
}

func isHex(c byte) bool {
	return (c >= '0' && c <= '9') || (c >= 'A' && c <= 'F') || (c >= 'a' && c <= 'f')
}

// decodeBinaryItems splits a mode-1 payload into named raw values.
func decodeBinaryItems(payload []byte) []KeyValue {
	var out []KeyValue
	i := 0
	for i+2 <= len(payload) {
		nl := int(binary.LittleEndian.Uint16(payload[i:]))
		i += 2
		if i+nl+2 > len(payload) {
			break
		}
		name := string(payload[i : i+nl])
		i += nl
		dl := int(binary.LittleEndian.Uint16(payload[i:]))
		i += 2
		if i+dl > len(payload) {
			break
		}
		out = append(out, KeyValue{name, payload[i : i+dl]})
		i += dl
	}
	return out
}

func floats(b []byte) []float64 {
	out := make([]float64, len(b)/4)
	for k := range out {
		out[k] = round2(float64(math.Float32frombits(binary.LittleEndian.Uint32(b[4*k:]))))
	}
	return out
}

func intVal(b []byte) int64 {
	switch len(b) {
	case 1:
		return int64(b[0])
	case 2:
		return int64(int16(binary.LittleEndian.Uint16(b)))
	case 4:
		return int64(int32(binary.LittleEndian.Uint32(b)))
	}
	return 0
}

func round2(v float64) float64 { return math.Round(v*100) / 100 }

// applyItems fills a RobotState from decoded Ethernet Slave items.
func applyItems(s *RobotState, items []KeyValue) {
	do := map[int]int{}
	di := map[int]int{}
	for _, it := range items {
		v := it.Value
		switch it.Key {
		case "Robot_Link":
			s.Link = intVal(v) != 0
		case "Robot_Error":
			s.Error = intVal(v) != 0
		case "Error_Code":
			s.ErrorCode = intVal(v)
		case "ESTOP":
			s.EStop = intVal(v) != 0
		case "Project_Run":
			s.ProjectRunning = intVal(v) != 0
		case "Project_Pause":
			s.ProjectPaused = intVal(v) != 0
		case "Project_Speed":
			s.SpeedPct = intVal(v)
		case "MA_Mode":
			switch intVal(v) {
			case 1:
				s.Mode = "auto"
			case 2:
				s.Mode = "manual"
			default:
				s.Mode = "unknown"
			}
		case "Joint_Angle":
			s.Joints = floats(v)
		case "Coord_Robot_Tool":
			s.TCP = floats(v)
		case "Coord_Robot_Flange":
			s.Flange = floats(v)
		case "End_AI0":
			if len(v) == 4 {
				s.EndAI0 = floats(v)[0]
			}
		default:
			var idx int
			if n, _ := fmt.Sscanf(it.Key, "End_DO%d", &idx); n == 1 {
				do[idx] = int(intVal(v))
			} else if n, _ := fmt.Sscanf(it.Key, "End_DI%d", &idx); n == 1 {
				di[idx] = int(intVal(v))
			}
		}
	}
	s.EndDO = mapToSlice(do)
	s.EndDI = mapToSlice(di)
	if len(s.EndDO) > 0 {
		s.GripperClosed = s.EndDO[0] == 1 // End DO0 ON = closed (tested on our gripper)
	}
}

func mapToSlice(m map[int]int) []int {
	if len(m) == 0 {
		return nil
	}
	max := 0
	for k := range m {
		if k > max {
			max = k
		}
	}
	out := make([]int, max+1)
	for k, v := range m {
		out[k] = v
	}
	return out
}

// ---------- Telemetry service ----------

type Telemetry struct {
	addr string // "ip:5891", "sim" or "" (disabled)
	hub  *Hub

	mu    sync.Mutex
	state RobotState
	times []time.Time
}

func NewTelemetry(robot string, hub *Hub) *Telemetry {
	t := &Telemetry{hub: hub}
	switch robot {
	case "":
		t.state = RobotState{Status: "disabled", Detail: "start the dashboard with -robot <ip> (or -robot sim)"}
	case "sim":
		t.addr = "sim"
		t.state = RobotState{Status: "sim", Source: "simulator", Simulated: true}
	default:
		host := robot
		if _, _, err := net.SplitHostPort(robot); err != nil {
			host = net.JoinHostPort(robot, "5891")
		}
		t.addr = host
		t.state = RobotState{Status: "connecting", Source: host}
	}
	return t
}

func (t *Telemetry) snapshot() RobotState {
	t.mu.Lock()
	defer t.mu.Unlock()
	s := t.state
	if s.Status == "live" && time.Since(time.UnixMilli(s.UpdatedMs)) > 2*time.Second {
		s.Status = "stale"
	}
	s.RateHz = t.rate()
	return s
}

func (t *Telemetry) rate() float64 {
	cut := time.Now().Add(-2 * time.Second)
	n := 0
	for _, tm := range t.times {
		if tm.After(cut) {
			n++
		}
	}
	return math.Round(float64(n)/2*10) / 10
}

func (t *Telemetry) markFrame() {
	now := time.Now()
	t.times = append(t.times, now)
	if len(t.times) > 400 {
		t.times = t.times[len(t.times)-200:]
	}
}

// Run publishes "robot" events at 5 Hz and keeps the data source going.
func (t *Telemetry) Run(stop <-chan struct{}) {
	switch t.addr {
	case "":
	case "sim":
		go t.runSim(stop)
	default:
		go t.runTCP(stop)
	}
	tick := time.NewTicker(200 * time.Millisecond)
	defer tick.Stop()
	for {
		b, _ := json.Marshal(t.snapshot())
		t.hub.Publish("robot", b)
		select {
		case <-stop:
			return
		case <-tick.C:
		}
	}
}

func (t *Telemetry) setStatus(status, detail string) {
	t.mu.Lock()
	t.state.Status, t.state.Detail = status, detail
	t.mu.Unlock()
}

func (t *Telemetry) runTCP(stop <-chan struct{}) {
	backoff := time.Second
	for {
		select {
		case <-stop:
			return
		default:
		}
		t.setStatus("connecting", "")
		conn, err := net.DialTimeout("tcp", t.addr, 3*time.Second)
		if err != nil {
			t.setStatus("offline", shortErr(err.Error()))
			time.Sleep(backoff)
			if backoff < 10*time.Second {
				backoff *= 2
			}
			continue
		}
		backoff = time.Second
		err = t.readLoop(conn, stop)
		conn.Close()
		t.setStatus("offline", shortErr(fmt.Sprint(err)))
		time.Sleep(time.Second)
	}
}

func (t *Telemetry) readLoop(conn net.Conn, stop <-chan struct{}) error {
	r := bufio.NewReaderSize(conn, 64<<10)
	buf := make([]byte, 0, 128<<10)
	chunk := make([]byte, 32<<10)
	for {
		select {
		case <-stop:
			return errors.New("stopped")
		default:
		}
		conn.SetReadDeadline(time.Now().Add(3 * time.Second))
		n, err := r.Read(chunk)
		if err != nil {
			return err
		}
		buf = append(buf, chunk[:n]...)
		for {
			f, used, err := nextFrame(buf)
			if err == errIncomplete {
				buf = append(buf[:0], buf[used:]...)
				break
			}
			buf = buf[used:]
			if err != nil {
				continue
			}
			t.handleFrame(f)
		}
		if len(buf) > 1<<20 { // garbage protection
			buf = buf[:0]
		}
	}
}

func (t *Telemetry) handleFrame(f tmFrame) {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.state.Frames++
	if !f.ChecksumOK {
		t.state.ChecksumErrors++
	}
	if f.Mode != "1" {
		t.state.Status = "live"
		t.state.Detail = "Ethernet Slave is not in binary mode — set it to binary in TMflow"
		return
	}
	applyItems(&t.state, decodeBinaryItems(f.Payload))
	t.state.Status, t.state.Detail = "live", ""
	t.state.UpdatedMs = time.Now().UnixMilli()
	t.markFrame()
}

// runSim produces plausible, clearly-labelled fake telemetry for working without the arm.
func (t *Telemetry) runSim(stop <-chan struct{}) {
	home := []float64{55.36, -18.49, 106.5, -1.93, 94.18, 10.11} // pose recorded in the lab
	start := time.Now()
	tick := time.NewTicker(50 * time.Millisecond)
	defer tick.Stop()
	for {
		select {
		case <-stop:
			return
		case <-tick.C:
		}
		el := time.Since(start).Seconds()
		j := make([]float64, 6)
		for k := range j {
			j[k] = round2(home[k] + 6*math.Sin(el*0.35+float64(k)*0.9)*(1-0.12*float64(k)))
		}
		closed := int(el/4)%2 == 1
		do0 := 0
		if closed {
			do0 = 1
		}
		x := 312.8 + 40*math.Sin(el*0.35)
		y := 254.0 + 40*math.Cos(el*0.3)
		t.mu.Lock()
		t.state = RobotState{
			Status: "sim", Source: "simulator", Simulated: true, Link: true, Mode: "manual", SpeedPct: 5,
			ProjectRunning: true, Joints: j,
			TCP:           []float64{round2(x), round2(y), round2(343.6 + 15*math.Sin(el*0.5)), 177.21, -4.62, 135.48},
			Flange:        []float64{round2(x + 2.7), round2(y - 10.5), round2(458.1 + 15*math.Sin(el*0.5)), 177.21, -4.62, 135.48},
			GripperClosed: closed, EndDO: []int{do0, 0, 0, 0}, EndDI: []int{1, 0, 0}, EndAI0: 2.23,
			UpdatedMs: time.Now().UnixMilli(), Frames: t.state.Frames + 1,
		}
		t.markFrame()
		t.mu.Unlock()
	}
}
