open Yojson.Basic.Util
open Kernel
let text k j =
  let v=to_string (member k j) in
  if String.trim v="" then failwith ("blank "^k); v
let exact keys j =
  if List.sort compare keys <> List.sort compare (List.map fst (to_assoc j))
  then failwith "missing, duplicate or unexpected fields"
let validate_request contract facts req =
  exact ["task";"revision";"cap";"entry";"provider";"sink";"request"] req;
  ignore (text "task" req);
  ignore (text "request" req);
  if text "revision" req <> text "revision" facts ||
     text "cap" req <> text "id" contract ||
     text "provider" req <> text "provider" contract ||
     member "entries" contract <> `List [`String (text "entry" req)] ||
     member "sinks" contract <> `List [`String (text "sink" req)]
  then failwith "request does not match trusted inputs"

(* Budget counts the compact JSON context alone, including escaped strings. *)
let task_context base memory req budget =
  if budget < 0 then failwith "negative budget";
  let records = context base memory |> member "memory" |> to_list in
  let build items = `Assoc [
    "task",req;
    "rules",`List [
      `String "Every path from entry to sink must pass through provider.";
      `String "Entry must reach provider and provider must reach sink."
    ];
    "memory",`List items] in
  let minimum = String.length (Yojson.Basic.to_string (build [])) in
  if budget < minimum then
    2, ["decision",`String "unknown"; "reason",`String "budget_too_small";
        "minimum_bytes",`Int minimum]
  else
    (* A prefix of the dependency-first order cannot orphan a record. *)
    let rec pack used acc = function
      | [] -> used, List.rev acc
      | item::rest ->
        let size = String.length (Yojson.Basic.to_string item) +
                   (if acc=[] then 0 else 1) in
        if size > budget - used then used, List.rev acc
        else pack (used+size) (item::acc) rest in
    let used,items = pack minimum [] records in
    0, ["decision",`String "pass"; "bytes",`Int used;
        "omitted",`Int (List.length records - List.length items);
        "context",build items]

let check issue contract facts memory req response =
  validate_request contract facts req;
  exact ["task";"revision";"cap";"calls";"uses";"claim"] response;
  let claim=text "claim" response in
  let uses=List.map to_string (to_list (member "uses" response)) in
  let report code issues =
    let decision=match code with 0->"pass"|1->"block"|_->"unknown" in
    code,["task",member "task" req;"decision",`String decision;"claim",`String claim;
          "agrees",`Bool (claim=decision);"issues",`List issues] in
  let mismatch=List.filter (fun k->text k req<>text k response) ["task";"revision";"cap"] in
  let problem kind value = `Assoc ["kind",`String kind;"value",`String value] in
  if mismatch<>[] then report 1 (List.map (problem "binding") mismatch)
  else
  let errors xs =
    if List.exists (function Gap _ -> false | _ -> true) xs then 1 else 2 in
  match verify (load contract facts) with
  | Error xs -> report (errors xs) (List.map issue xs)
  | Ok base ->
    let allowed=context base memory |> member "memory" |> to_list |> List.map (text "id") in
    let invalid=List.filter (fun id->not (List.mem id allowed)) uses
      |> List.map (problem "invalid_memory") in
    (* Only the proposed calls come from the agent. *)
    let candidate=`Assoc (("calls",member "calls" response)::List.remove_assoc "calls" (to_assoc facts)) in
    match verify (load contract candidate) with
    | Ok _ -> report (if invalid=[] then 0 else 1) invalid
    | Error xs -> report (if invalid=[] then errors xs else 1) (List.map issue xs @ invalid)
