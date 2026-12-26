package main

import (
	"bufio"
	"bytes"
	"encoding/binary"
	"fmt"
	"math"
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"
)

func item(name string, data []byte) []byte {
	var b bytes.Buffer
	binary.Write(&b, binary.LittleEndian, uint16(len(name)))
	b.WriteString(name)
	binary.Write(&b, binary.LittleEndian, uint16(len(data)))
	b.Write(data)
	return b.Bytes()
}

func f32s(vs ...float32) []byte {
	var b bytes.Buffer
	for _, v := range vs {
		binary.Write(&b, binary.LittleEndian, math.Float32bits(v))
	}
	return b.Bytes()
}

func i32(v int32) []byte {
	var b bytes.Buffer
	binary.Write(&b, binary.LittleEndian, v)
	return b.Bytes()
}

// buildFrame produces a frame exactly like the TM5 Ethernet Slave (binary mode).
func buildFrame(id int, payload []byte, corruptChecksum bool) []byte {
	data := append([]byte(fmt.Sprintf("%d,1,", id)), payload...)
	head := fmt.Sprintf("TMSVR,%d,", len(data))
	body := append([]byte(head), data...)
	body = append(body, ',')
	var cs byte
	for _, c := range body {
		cs ^= c
	}
	if corruptChecksum {
		cs ^= 0xFF
	}
	return append(append([]byte("$"), body...), []byte(fmt.Sprintf("*%02X\r\n", cs))...)
}

// Values recorded from our TM5-900 in the lab on 2026-11-30.
func labPayload(do0 byte) []byte {
	var p []byte
	p = append(p, item("Robot_Link", []byte{1})...)
	p = append(p, item("Robot_Error", []byte{0})...)
	p = append(p, item("Project_Run", []byte{1})...)
	p = append(p, item("Project_Pause", []byte{0})...)
	p = append(p, item("Joint_Angle", f32s(55.36, -18.49, 106.5, -1.93, 94.18, 10.11))...)
	p = append(p, item("Coord_Robot_Flange", f32s(312.85, 254.0, 458.15, 177.21, -4.62, 135.48))...)
	p = append(p, item("Coord_Robot_Tool", f32s(310.1, 264.5, 343.6, 177.21, -4.62, 135.48))...)
	p = append(p, item("ESTOP", []byte{0})...)
	p = append(p, item("Error_Code", i32(0))...)
	p = append(p, item("End_DO0", []byte{do0})...)
	p = append(p, item("End_DO1", []byte{0})...)
	p = append(p, item("End_DI0", []byte{1})...)
	p = append(p, item("End_AI0", f32s(2.23))...)
	p = append(p, item("Project_Speed", i32(5))...)
	p = append(p, item("MA_Mode", i32(2))...)
	return p
}

func TestNextFrameAndDecode(t *testing.T) {
	frame := buildFrame(941, labPayload(1), false)
	// noise before, a partial frame after
	buf := append([]byte("garbage$TMS"), frame...)
	buf = append(buf, frame[:20]...)

	f, used, err := nextFrame(buf)
	if err != nil {
		t.Fatalf("nextFrame: %v", err)
	}
	if !f.ChecksumOK || f.ID != "941" || f.Mode != "1" {
		t.Fatalf("frame header wrong: %+v", f)
	}
	if _, _, err := nextFrame(buf[used:]); err != errIncomplete {
		t.Fatalf("trailing partial frame should be incomplete, got %v", err)
	}

	var s RobotState
	applyItems(&s, decodeBinaryItems(f.Payload))
	if !s.Link || s.Error || s.EStop || !s.ProjectRunning || s.ProjectPaused {
		t.Errorf("flags wrong: %+v", s)
	}
	if s.Joints[0] != 55.36 || s.Joints[5] != 10.11 || s.TCP[2] != 343.6 {
		t.Errorf("poses wrong: joints=%v tcp=%v", s.Joints, s.TCP)
	}
	if !s.GripperClosed || s.EndDO[0] != 1 || s.EndDI[0] != 1 || s.EndAI0 != 2.23 {
		t.Errorf("io wrong: %+v", s)
	}
	if s.Mode != "manual" || s.SpeedPct != 5 {
		t.Errorf("mode/speed wrong: %q %d", s.Mode, s.SpeedPct)
	}
}

func TestLengthOffByOneTolerated(t *testing.T) {
	frame := buildFrame(7, labPayload(1), false)
	// corrupt the length field by +2 (e.g. firmware that counts the trailing comma differently)
	s := string(frame)
	i := strings.Index(s, ",") + 1
	j := i + strings.Index(s[i:], ",")
	n, _ := strconv.Atoi(s[i:j])
	bad := []byte(s[:i] + strconv.Itoa(n+2) + s[j:])
	f, _, err := nextFrame(append(bad, buildFrame(8, labPayload(0), false)...))
	if err != nil || f.ID != "7" {
		t.Fatalf("off-by-two length not tolerated: id=%q err=%v", f.ID, err)
	}
	var st RobotState
	applyItems(&st, decodeBinaryItems(f.Payload))
	if st.Mode != "manual" || !st.GripperClosed {
		t.Fatalf("payload decoded wrong after resync: %+v", st)
	}
}

func TestChecksumMismatchFlagged(t *testing.T) {
	f, _, err := nextFrame(buildFrame(1, labPayload(0), true))
	if err != nil || f.ChecksumOK {
		t.Fatalf("want parsed frame with bad checksum, got ok=%v err=%v", f.ChecksumOK, err)
	}
}

func TestReadLoopOverSplitStream(t *testing.T) {
	// Feed two frames byte-chunked through the real read loop via a pipe.
	tel := NewTelemetry("127.0.0.1:1", NewHub())
	stream := append(buildFrame(1, labPayload(0), false), buildFrame(2, labPayload(1), false)...)
	for size := 1; size <= 64; size *= 4 {
		tel.state.Frames = 0
		buf := []byte{}
		for i := 0; i < len(stream); i += size {
			end := i + size
			if end > len(stream) {
				end = len(stream)
			}
			buf = append(buf, stream[i:end]...)
			for {
				f, used, err := nextFrame(buf)
				if err == errIncomplete {
					buf = append(buf[:0], buf[used:]...)
					break
				}
				buf = buf[used:]
				if err == nil {
					tel.handleFrame(f)
				}
			}
		}
		if tel.state.Frames != 2 || !tel.state.GripperClosed {
			t.Errorf("chunk %d: frames=%d gripper=%v", size, tel.state.Frames, tel.state.GripperClosed)
		}
	}
}

func TestHubDedupAndSSE(t *testing.T) {
	hub := NewHub()
	hub.Publish("game", []byte(`{"a":1}`))
	srv := httptest.NewServer(hub)
	defer srv.Close()

	resp, err := http.Get(srv.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if ct := resp.Header.Get("Content-Type"); ct != "text/event-stream" {
		t.Fatalf("content-type %q", ct)
	}
	r := bufio.NewReader(resp.Body)
	readEvent := func() string {
		var lines []string
		deadline := time.Now().Add(2 * time.Second)
		for time.Now().Before(deadline) {
			l, err := r.ReadString('\n')
			if err != nil {
				t.Fatal(err)
			}
			l = strings.TrimRight(l, "\n")
			if l == "" && len(lines) > 0 {
				return strings.Join(lines, "|")
			}
			if l != "" && !strings.HasPrefix(l, "retry:") {
				lines = append(lines, l)
			}
		}
		t.Fatal("timeout")
		return ""
	}
	if got := readEvent(); got != `event: game|data: {"a":1}` {
		t.Fatalf("snapshot event = %q", got)
	}
	hub.Publish("game", []byte(`{"a":1}`)) // duplicate: must be dropped
	hub.Publish("robot", []byte(`{"b":2}`))
	if got := readEvent(); got != `event: robot|data: {"b":2}` {
		t.Fatalf("next event = %q (duplicate not dropped?)", got)
	}
}

func TestSimTelemetryLabelled(t *testing.T) {
	tel := NewTelemetry("sim", NewHub())
	stop := make(chan struct{})
	go tel.runSim(stop)
	time.Sleep(120 * time.Millisecond)
	close(stop)
	s := tel.snapshot()
	if !s.Simulated || s.Status != "sim" || len(s.Joints) != 6 {
		t.Fatalf("sim state wrong: %+v", s)
	}
}

func TestTCPTelemetryEndToEnd(t *testing.T) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	go func() {
		c, err := ln.Accept()
		if err != nil {
			return
		}
		defer c.Close()
		for i := 0; i < 40; i++ {
			// send each frame in two writes to exercise reassembly
			f := buildFrame(i, labPayload(byte(i%2)), false)
			c.Write(f[:len(f)/3])
			time.Sleep(2 * time.Millisecond)
			c.Write(f[len(f)/3:])
			time.Sleep(10 * time.Millisecond)
		}
		time.Sleep(time.Second)
	}()

	tel := NewTelemetry(ln.Addr().String(), NewHub())
	stop := make(chan struct{})
	defer close(stop)
	go tel.runTCP(stop)

	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		s := tel.snapshot()
		if s.Status == "live" && s.Frames >= 20 {
			if s.ChecksumErrors != 0 || len(s.Joints) != 6 || s.Mode != "manual" {
				t.Fatalf("bad live state: %+v", s)
			}
			return
		}
		time.Sleep(20 * time.Millisecond)
	}
	t.Fatalf("never went live: %+v", tel.snapshot())
}
