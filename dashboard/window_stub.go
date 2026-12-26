//go:build !app

package main

import "errors"

// appBuild is false in the plain build: no cgo / WebKitGTK needed, browser UI only.
const appBuild = false

func runWindow(url string, width, height int) error {
	return errors.New("this binary was built without the native window — build it with `make app`")
}
