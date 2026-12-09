// Command gen_real_fixtures writes small real JPEG files used by the C tests.
// It only uses the Go standard library and is optional: the C suite skips
// these files when they have not been generated.
package main

import (
	"image"
	"image/color"
	"image/jpeg"
	"os"
	"path/filepath"
)

func writeColor(path string, width, height int, quality int) error {
	img := image.NewRGBA(image.Rect(0, 0, width, height))
	for y := 0; y < height; y++ {
		for x := 0; x < width; x++ {
			img.Set(x, y, color.RGBA{
				R: uint8((x * 255) / width),
				G: uint8((y * 255) / height),
				B: uint8(((x + y) * 255) / (width + height)),
				A: 255,
			})
		}
	}
	// Add a high-frequency rectangle so entropy data contains varied bytes.
	for y := 4; y < 20; y++ {
		for x := 4; x < 32; x++ {
			if (x+y)%2 == 0 {
				img.Set(x, y, color.RGBA{R: 255, G: 255, B: 255, A: 255})
			} else {
				img.Set(x, y, color.RGBA{R: 0, G: 0, B: 0, A: 255})
			}
		}
	}
	file, err := os.Create(path)
	if err != nil {
		return err
	}
	defer file.Close()
	return jpeg.Encode(file, img, &jpeg.Options{Quality: quality})
}

func writeGray(path string, width, height int, quality int) error {
	img := image.NewGray(image.Rect(0, 0, width, height))
	for y := 0; y < height; y++ {
		for x := 0; x < width; x++ {
			img.SetGray(x, y, color.Gray{Y: uint8((x*7 + y*13) % 256)})
		}
	}
	file, err := os.Create(path)
	if err != nil {
		return err
	}
	defer file.Close()
	return jpeg.Encode(file, img, &jpeg.Options{Quality: quality})
}

func main() {
	dir := "tests/fixtures"
	if len(os.Args) > 1 {
		dir = os.Args[1]
	}
	if err := os.MkdirAll(dir, 0o755); err != nil {
		panic(err)
	}
	if err := writeColor(filepath.Join(dir, "real-baseline-color.jpg"), 64, 48, 85); err != nil {
		panic(err)
	}
	if err := writeGray(filepath.Join(dir, "real-baseline-gray.jpg"), 32, 32, 75); err != nil {
		panic(err)
	}
	if err := writeColor(filepath.Join(dir, "real-high-quality.jpg"), 128, 96, 95); err != nil {
		panic(err)
	}
}
