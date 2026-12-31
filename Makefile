# innocent-kvm
#
#   make            build the bridge and fetch the one library the page needs
#   make test       run every test (Python, JavaScript, and the bridge end to end)
#   make run SWITCH=192.168.1.182
#                   serve the page on http://localhost:8080 and relay to that switch
#   make demo       the same against a stand-in switch on this machine, no hardware needed

SWITCH ?=
PORT ?= 8080

all: bridge/bridge web/vendor/forge.min.js

bridge/bridge: bridge/bridge.c
	$(MAKE) -C bridge

web/node_modules: web/package.json
	cd web && npm install --no-audit --no-fund
	touch web/node_modules

web/vendor/forge.min.js: web/node_modules
	cd web && npm run -s vendor

test: all
	python3 -m unittest discover -s tests
	cd web && node --test test/

run: all
	@test -n "$(SWITCH)" || { echo "usage: make run SWITCH=<address of the switch>"; exit 2; }
	bridge/bridge -l $(PORT) -w web $(SWITCH)

demo: all
	@echo "Open http://localhost:$(PORT)/ and connect to port 15 as Admin, with any password."
	@node web/test/fake-switch.js 12068 18192 13211 & trap "kill $$!" EXIT INT TERM; sleep 1; \
	  bridge/bridge -l $(PORT) -w web -s 12068 -v 18192 -m 13211 -M 127.0.0.1

clean:
	$(MAKE) -C bridge clean
	rm -rf web/vendor

.PHONY: all test run demo clean
