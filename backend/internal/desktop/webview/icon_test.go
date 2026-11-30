package webview

import (
	"encoding/binary"
	"testing"
)

// ico builds an icon file with one image of each size, whose bytes are
// the size repeated.
func ico(sizes ...int) []byte {
	head := make([]byte, 6+16*len(sizes))
	binary.LittleEndian.PutUint16(head[2:], 1)
	binary.LittleEndian.PutUint16(head[4:], uint16(len(sizes)))
	var body []byte
	for i, s := range sizes {
		e := 6 + 16*i
		if s < 256 {
			head[e] = byte(s)
		}
		binary.LittleEndian.PutUint32(head[e+8:], 4)
		binary.LittleEndian.PutUint32(head[e+12:], uint32(len(head)+len(body)))
		body = append(body, byte(s%256), byte(s%256), byte(s%256), byte(s%256))
	}
	return append(head, body...)
}

func TestIconImagePicksTheClosestSize(t *testing.T) {
	f := ico(16, 48, 256, 32)
	for _, c := range []struct{ want, got int }{{32, 32}, {16, 16}, {24, 32}, {40, 48}, {300, 256}, {8, 16}} {
		img, size, err := IconImage(f, c.want)
		if err != nil || size != c.got || int(img[0]) != c.got%256 {
			t.Errorf("want %d: got size %d img %v err %v", c.want, size, img, err)
		}
	}
}

func TestIconImageRefusesBrokenFiles(t *testing.T) {
	cut := ico(32)
	for name, f := range map[string][]byte{"empty": nil, "not an icon": []byte("PNG...."), "cut short": cut[:len(cut)-2]} {
		if _, _, err := IconImage(f, 32); err == nil {
			t.Errorf("%s: no error", name)
		}
	}
}
