.PHONY: test test-exhaustive clean
SOURCES = kernel.mli kernel.ml agent.ml source.ml main.ml

# Independent invocations must not share half-written OCaml objects. Publish
# by rename on the same filesystem, and keep the interface for the type test.
archguard: $(SOURCES) Makefile
	@set -eu; \
	build=$$(mktemp -d .archguard-build.XXXXXXXX); \
	trap 'rm -rf -- "$$build"' EXIT; \
	cp $(SOURCES) "$$build/"; \
	(cd "$$build" && ocamlc -custom -I +unix -I +yojson unix.cma yojson.cma $(SOURCES) -o archguard); \
	mv "$$build/kernel.cmi" .; \
	mv "$$build/archguard" .

test: archguard
	python3 test.py
	python3 replay.py
	python3 test_budget.py
	python3 -I -S -B -m unittest discover -s tests

test-exhaustive: archguard
	python3 -I -S -B tests/exhaustive_source.py

clean:
	rm -f *.cmi *.cmo archguard
