open Kernel
let emit code fields =
  print_endline (Yojson.Basic.to_string (`Assoc fields)); exit code
let read = Yojson.Basic.from_file
let issue = function
  | Bypass p -> `Assoc ["kind",`String "R1";"path",`List (List.map (fun s->`String s) p)]
  | Missing n -> `Assoc ["kind",`String "R2";"from",`String n]
  | Gap g -> `Assoc ["kind",`String "unknown";"reason",`String g]
let () = try
  (match Array.to_list Sys.argv with
  | [_;"agent";c;f;m;req] -> let code,fields=Agent.check issue (read c) (read f) (read m) (read req) (Yojson.Basic.from_channel stdin) in emit code fields
  | _ -> ());
  let c,f,output = match Array.to_list Sys.argv with
    | [_;"check";"--contract";c;"--facts";f;"--json"] -> c,f,(fun _ _ _ -> 0,["decision",`String "pass"])
    | [_;"context";"--contract";c;"--facts";f;"--memory";m;"--json"] -> c,f,(fun _ _ s -> 0,["decision",`String "pass";"context",context s (read m)])
    | [_;"task-context";c;f;m;r;b] ->
      c,f,(fun contract facts s ->
        let req = read r in
        Agent.validate_request contract facts req;
        Agent.task_context s (read m) req (int_of_string b))
    | _ -> failwith "expected task-context C F M REQUEST BYTES or check --contract C --facts F --json or context --contract C --facts F --memory M --json" in
  let contract,facts = read c,read f in
  match verify (load contract facts) with
  | Ok s -> let code,fields = output contract facts s in emit code fields
  | Error xs ->
    let block=List.exists (function Gap _ -> false | _ -> true) xs in
    emit (if block then 1 else 2) ["decision",`String (if block then "block" else "unknown");"issues",`List (List.map issue xs)]
with ex -> emit 3 ["decision",`String "error";"message",`String (Printexc.to_string ex)]
