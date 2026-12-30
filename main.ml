open Kernel
let emit code fields =
  print_endline (Yojson.Basic.to_string (`Assoc fields)); exit code
let read = Yojson.Basic.from_file
let issue = function
  | Bypass p -> `Assoc ["kind",`String "R1";"path",`List (List.map (fun s->`String s) p)]
  | Missing n -> `Assoc ["kind",`String "R2";"from",`String n]
  | Gap g -> `Assoc ["kind",`String "unknown";"reason",`String g]
let usage = {|ArchGuard 0.4
  archguard scan --policy FILE --root DIR --json
  archguard compare --policy FILE --base DIR --head DIR [--proposed-policy FILE] --json
  archguard check --contract C --facts F --json
  archguard context --contract C --facts F --memory M --json
  archguard task-context C F M REQUEST BYTES
  archguard agent C F M REQUEST < RESPONSE

scan and compare read a closed Python source directory and routes.json.
Use a trusted policy outside the scanned tree. Other commands use supplied facts.
Exit codes: 0 pass, 1 block, 2 unknown, 3 error.|}

let with_facts args =
  let c,f,output = match args with
    | [_;"check";"--contract";c;"--facts";f;"--json"] -> c,f,(fun _ _ _ -> 0,["decision",`String "pass"])
    | [_;"context";"--contract";c;"--facts";f;"--memory";m;"--json"] -> c,f,(fun _ _ s -> 0,["decision",`String "pass";"context",context s (read m)])
    | [_;"task-context";c;f;m;r;b] ->
      c,f,(fun contract facts s ->
        let req = read r in
        Agent.validate_request contract facts req;
        Agent.task_context s (read m) req (int_of_string b))
    | _ -> failwith "invalid arguments; see archguard --help" in
  let contract,facts = read c,read f in
  match verify (load contract facts) with
  | Ok s -> output contract facts s
  | Error xs ->
    let block=List.exists (function Gap _ -> false | _ -> true) xs in
    (if block then 1 else 2), ["decision",`String (if block then "block" else "unknown");"issues",`List (List.map issue xs)]

let run = function
  | [_;"--help"] -> print_endline usage; exit 0
  | [_;"--version"] -> print_endline "ArchGuard 0.4"; exit 0
  | [_;"scan";"--policy";p;"--root";root;"--json"] -> Source.scan issue p root
  | [_;"compare";"--policy";p;"--base";b;"--head";h;"--json"] ->
    Source.compare_trees issue p b h None
  | [_;"compare";"--policy";p;"--base";b;"--head";h;"--proposed-policy";q;"--json"] ->
    Source.compare_trees issue p b h (Some q)
  | [_;"agent";c;f;m;req] ->
    Agent.check issue (read c) (read f) (read m) (read req) (Yojson.Basic.from_channel stdin)
  | args -> with_facts args

let () = try
  let code,fields = run (Array.to_list Sys.argv) in emit code fields
with ex -> emit 3 ["decision",`String "error";"message",`String (Printexc.to_string ex)]
