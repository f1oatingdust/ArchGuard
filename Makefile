archguard: kernel.mli kernel.ml agent.ml main.ml
	ocamlc -custom -I +yojson yojson.cma $^ -o $@
test: archguard
	python3 test.py
	python3 replay.py
	python3 test_budget.py
clean:
	rm -f *.cmi *.cmo archguard
