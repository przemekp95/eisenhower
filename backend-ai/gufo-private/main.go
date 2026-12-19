// Private ingress for the pinned Gufo engine. Only loopback can reach the raw API.
package main

import (
	"crypto/sha256"
	"crypto/subtle"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/exec"
	"strings"
	"time"
)

const model = "Qwen4-35B-A3B-Gufo"
const shard = "/mnt/models/UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-0000"
const projector = "/mnt/models/mmproj-BF16.gguf"

func handler(u *url.URL, key string) http.Handler {
	proxy := httputil.ReverseProxy{Rewrite: func(p *httputil.ProxyRequest) {
		p.SetURL(u)
		p.Out.Host = u.Host
		p.Out.URL.Path = strings.TrimPrefix(p.In.URL.Path, "/api")
		p.Out.URL.RawPath = ""
		p.Out.Header = make(http.Header)
		p.Out.Header.Set("Content-Type", "application/json")
	}}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if key == "" || len(r.Header.Values("Authorization")) != 1 || subtle.ConstantTimeCompare([]byte(r.Header.Get("Authorization")), []byte("Bearer "+key)) != 1 {
			w.WriteHeader(401)
			return
		}
		if !((r.Method == "GET" && r.RequestURI == "/api/v1/models") || (r.Method == "POST" && r.RequestURI == "/api/v1/chat/completions")) {
			http.NotFound(w, r)
			return
		}
		r.Body = http.MaxBytesReader(w, r.Body, 4<<20)
		proxy.ServeHTTP(w, r)
	})
}
func probe(base, key string) error {
	c := http.Client{Timeout: 4 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	for _, auth := range []bool{false, true} {
		r, err := http.NewRequest("GET", base+"/api/v1/models", nil)
		if err != nil {
			return err
		}
		if auth {
			r.Header.Set("Authorization", "Bearer "+key)
		}
		res, err := c.Do(r)
		if err != nil {
			return err
		}
		defer res.Body.Close()
		if !auth {
			if res.StatusCode != 401 {
				return fmt.Errorf("unprotected endpoint")
			}
			continue
		}
		var body struct{ Data []struct{ ID string } }
		if res.StatusCode != 200 || json.NewDecoder(res.Body).Decode(&body) != nil || len(body.Data) != 1 || body.Data[0].ID != model {
			return fmt.Errorf("wrong model or credentials")
		}
	}
	return nil
}
func main() {
	key := os.Getenv("INFERENCE_API_KEY")
	os.Unsetenv("INFERENCE_API_KEY")
	if strings.TrimSpace(key) == "" {
		log.Fatal("missing credential")
	}
	if len(os.Args) > 1 {
		if os.Args[1] != "probe" {
			log.Fatal("unexpected argument")
		}
		if err := probe("http://127.0.0.1:18335", key); err != nil {
			log.Fatal(err)
		}
		return
	}
	for path, want := range map[string]string{
		shard + "1-of-00002.gguf": "df7f699db92f4950ec820c89925eb40d912ea6a4c3f0388610b37ffe8a9421e6",
		shard + "2-of-00002.gguf": "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4",
		projector:                 "db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e"} {
		f, err := os.Open(path)
		if err != nil {
			log.Fatal(err)
		}
		h := sha256.New()
		_, err = io.Copy(h, f)
		f.Close()
		if err != nil || fmt.Sprintf("%x", h.Sum(nil)) != want {
			log.Fatal("weight mismatch")
		}
	}
	cmd := exec.Command("/bin/gufo", "serve", "llm", "--model", shard+"1-of-00002.gguf", "--served-model-name", model, "--context", "131072", "--host", "127.0.0.1", "--port", "8001", "--mmproj", projector, "--speculative", "mtp", "--think", "off", "--sessions", "2")
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if err := cmd.Start(); err != nil {
		log.Fatal(err)
	}
	go func() { log.Fatal("engine exited: ", cmd.Wait()) }()
	u, _ := url.Parse("http://127.0.0.1:8001")
	s := http.Server{Addr: ":18335", Handler: handler(u, key), ReadTimeout: 15 * time.Second, WriteTimeout: 130 * time.Second, IdleTimeout: 30 * time.Second}
	log.Fatal(s.ListenAndServe())
}
