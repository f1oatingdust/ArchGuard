open Kernel
open Yojson.Basic.Util

(* Paths are argv values. Only the installed frontend runs, never a project
   script. Keep the subprocess private: there is no "accept report" command. *)
let extract paths =
  let exe = Unix.realpath Sys.executable_name in
  let script = Filename.concat (Filename.dirname exe) "frontend/extract.py" in
  let argv = ["python3"; "-I"; "-S"; "-B"; "-X"; "utf8"; script; exe] @ paths in
  let channel =
    try Unix.open_process_args_in "python3" (Array.of_list argv) with
    | Unix.Unix_error (Unix.ENOENT, _, _) -> failwith "source checks require python3 on PATH" in
  let output =
    try In_channel.input_all channel
    with ex -> ignore (Unix.close_process_in channel); raise ex in
  match Unix.close_process_in channel with
  | Unix.WEXITED 0 ->
    let response = Yojson.Basic.from_string output in
    (match member "error" response with
     | `Null -> response
     | value -> failwith (to_string value))
  | _ -> failwith "source extraction failed; check Python 3.10+ and frontend installation"

let text key obj = member key obj |> to_string
let strings key obj = member key obj |> to_list |> List.map to_string
let decision = function
  | 0 -> `String "pass" | 1 -> `String "block" | _ -> `String "unknown"

let header kind code =
  ["schema", `Int 1; "kind", `String kind; "decision", decision code]

(* A graph may collapse parallel edges. Keep all sites in coverage and
   select one deterministic source location per hop of a shortest witness. *)
let witness sites path =
  let rec hops acc = function
    | src :: (dst :: _ as rest) ->
      hops (Hashtbl.find sites (src, dst) :: acc) rest
    | _ -> List.rev acc in
  `Assoc ["kind", `String "R1";
          "path", `List (List.map (fun x -> `String x) path);
          "sites", `List (hops [] path)]

let evaluate issue evidence =
  let contract = member "contract" evidence
  and subject = member "subject" evidence
  and coverage = member "coverage" evidence in
  let sites = member "sites" coverage |> to_list in
  let index = Hashtbl.create 32 in
  let calls = List.map (fun site ->
    let src = text "src" site and dst = text "dst" site in
    if not (Hashtbl.mem index (src,dst)) then Hashtbl.add index (src,dst) site;
    `List [`String src; `String dst]) sites in
  let effects = strings "effects" coverage and sinks = strings "sinks" contract in
  let unclassified = List.filter_map (fun endpoint ->
    if List.mem endpoint sinks then None
    else Some (`String ("unclassified write: " ^ endpoint))) effects in
  let gaps = to_list (member "gaps" evidence) @ unclassified in
  let facts = `Assoc ["revision", member "tree" subject;
                      "nodes", member "nodes" evidence;
                      "calls", `List calls; "gaps", `List gaps] in
  let raw = load contract facts in
  (* An isolated writer is a scope question. It must not hide an R2 failure
     in a completely resolved graph, nor authorize a pass on its own. *)
  let unowned = unowned_call raw effects in
  let orphans = List.filter_map (fun site ->
    let src = text "src" site and dst = text "dst" site in
    if unowned src dst then
      Some (Gap (Printf.sprintf "unowned write path: %s -> %s at %s:%d"
                   src dst (text "file" site) (member "line" site |> to_int)))
    else None) sites in
  let findings = match verify raw with
    | Ok _ -> orphans
    | Error errors -> errors @ orphans in
  let has_gap = List.exists (function Gap _ -> true | _ -> false) findings in
  let rule violated =
    if List.exists violated findings then 1 else if has_gap then 2 else 0 in
  let r1 = rule (function Bypass _ -> true | _ -> false)
  and r2 = rule (function Missing _ -> true | _ -> false) in
  let code = if r1 = 1 || r2 = 1 then 1 else if has_gap then 2 else 0 in
  let explain = function Bypass path -> witness index path | other -> issue other in
  let rules = `Assoc ["R1", decision r1; "R2", decision r2; "R3", `String "not_run"] in
  code, header "scan" code @
        ["subject", subject; "contract", contract; "coverage", coverage;
         "rules", rules; "issues", `List (List.map explain findings)]

let scan issue policy root =
  extract [policy; root] |> member "head" |> evaluate issue

let compare_trees issue policy base head proposed =
  let data = extract ([policy; head; base] @ Option.to_list proposed) in
  let report name = member name data |> evaluate issue in
  let _,before = report "base" and code,after = report "head" in
  let changed,extra = match proposed with
    | None -> false, []
    | Some _ ->
      let _,candidate = report "proposed" in
      let digest fields = text "policy" (List.assoc "subject" fields) in
      digest candidate <> digest after, ["proposed", `Assoc candidate] in
  (* A broken base may be fixed. Only the protected policy on the head
     decides structural violations. A policy change requires separate review. *)
  let final = if changed && code = 0 then 2 else code in
  let review = if changed then ["review", `String "policy_change"] else [] in
  final, header "compare" final @
         ["policy_changed", `Bool changed; "base", `Assoc before; "head", `Assoc after]
         @ review @ extra
