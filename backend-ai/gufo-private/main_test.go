package main

import (
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
)

func TestPrivate(t *testing.T) {
	hits := 0
	up := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits++
		if r.Header.Get("Authorization") != "" || r.URL.Path != "/v1/models" {
			t.Error("wrong upstream request")
		}
		w.Write([]byte(`{"data":[{"id":"Qwen4-35B-A3B-Gufo"}]}`))
	}))
	defer up.Close()
	u, _ := url.Parse(up.URL)
	k := strings.Repeat("x", 32)
	s := httptest.NewServer(handler(u, k))
	defer s.Close()
	if err := probe(s.URL, k); err != nil {
		t.Fatal(err)
	}
	for _, item := range []struct {
		path, key string
		status    int
	}{{"/api/v1/models", "bad", 401}, {"/api/v1/admin", k, 404}, {"/api/v1/models?x=1", k, 404}, {"/v1/models", k, 404}} {
		req, _ := http.NewRequest("GET", s.URL+item.path, nil)
		req.Header.Set("Authorization", "Bearer "+item.key)
		resp, err := http.DefaultClient.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != item.status {
			t.Error(item.path, resp.StatusCode)
		}
	}
	if hits != 1 {
		t.Fatal(hits)
	}
}
