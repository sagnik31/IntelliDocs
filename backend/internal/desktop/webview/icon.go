package webview

import (
	"encoding/binary"
	"errors"
)

// IconImage picks the image in an .ico file closest in size to want
// (preferring the larger) and returns its bytes, which Windows'
// CreateIconFromResourceEx takes as they are, and its size.
func IconImage(ico []byte, want int) ([]byte, int, error) {
	if len(ico) < 6 || binary.LittleEndian.Uint16(ico[0:]) != 0 || binary.LittleEndian.Uint16(ico[2:]) != 1 {
		return nil, 0, errors.New("not an icon file")
	}
	n := int(binary.LittleEndian.Uint16(ico[4:]))
	best, bestSize := -1, 0
	for i := 0; i < n; i++ {
		e := 6 + 16*i
		if e+16 > len(ico) {
			break
		}
		size := int(ico[e])
		if size == 0 {
			size = 256
		}
		if best < 0 || better(size, bestSize, want) {
			best, bestSize = i, size
		}
	}
	if best < 0 {
		return nil, 0, errors.New("the icon file has no images")
	}
	e := 6 + 16*best
	length := int(binary.LittleEndian.Uint32(ico[e+8:]))
	offset := int(binary.LittleEndian.Uint32(ico[e+12:]))
	if offset < 0 || length <= 0 || offset+length > len(ico) {
		return nil, 0, errors.New("the icon file is cut short")
	}
	return ico[offset : offset+length], bestSize, nil
}

// better: an exact size wins, then the smallest one at least want, then
// the largest below it.
func better(size, current, want int) bool {
	if current == want {
		return false
	}
	if size == want {
		return true
	}
	switch {
	case size >= want && current < want:
		return true
	case size >= want && current >= want:
		return size < current
	case size < want && current < want:
		return size > current
	}
	return false
}
