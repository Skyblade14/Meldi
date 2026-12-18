// Meldis eigener Caddy-Build: das offizielle Caddy plus das deSEC-Modul für die DNS-Challenge.
// Versionen stehen in go.mod, Prüfsummen in go.sum. Gebaut wird mit tools/caddy_bauen.py.
package main

import (
	caddycmd "github.com/caddyserver/caddy/v2/cmd"

	// Dieselben Module wie das offizielle Release.
	_ "github.com/caddyserver/caddy/v2/modules/standard"

	// DNS-Anbieter deSEC (dns.providers.desec)
	_ "github.com/caddy-dns/desec"
)

func main() {
	caddycmd.Main()
}
