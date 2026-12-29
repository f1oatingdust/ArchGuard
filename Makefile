archguard: kernel.mli kernel.ml main.ml
	ocamlc -custom -I +yojson yojson.cma $^ -o $@
test: archguard
	python3 test.py
clean:
	rm -f *.cmi *.cmo archguard
