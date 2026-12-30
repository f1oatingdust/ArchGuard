open Yojson.Basic.Util
module M = Map.Make(String)
module S = Set.Make(String)
type raw
type verified
type data = {cap:string; rev:string; gate:string; entries:string list;
             sinks:string list; graph:string list M.t; gaps:string list}
type _ snapshot = Raw : data -> raw snapshot | Verified : data -> verified snapshot
type issue = Bypass of string list | Missing of string | Gap of string

let str x = let s = to_string x in
  if String.trim s = "" then failwith "blank identifier"; s
let field k x = str (member k x)
let strings k x = List.map str (to_list (member k x))
let unique xs =
  if List.length xs <> S.cardinal (S.of_list xs) then failwith "duplicate key/id"
let fields keys x =
  let ks = List.map fst (to_assoc x) in unique ks;
  if List.sort compare keys <> List.sort compare ks then failwith ("expected fields: "^String.concat "," keys)
let load c f =
  fields ["id";"provider";"entries";"sinks"] c;
  fields ["revision";"nodes";"calls";"gaps"] f;
  let cap=field "id" c and gate=field "provider" c and entries=strings "entries" c
  and sinks=strings "sinks" c and nodes=strings "nodes" f in
  if entries=[] || sinks=[] then failwith "empty selectors";
  unique nodes; unique (gate::entries@sinks);
  let init=List.fold_left (fun g n -> M.add n [] g) M.empty nodes in
  let check n=if not (M.mem n init) then failwith ("unknown node "^n) in
  let graph=List.fold_left (fun g e -> match to_list e with
    | [a;b] -> let a=str a and b=str b in check a; check b;
      M.add a (b::M.find a g) g
    | _ -> failwith "invalid call") init (to_list (member "calls" f))
    |> M.map (List.sort_uniq String.compare) in
  let absent=List.filter (fun n -> not (M.mem n graph)) (gate::entries@sinks) in
  Raw {cap;gate;entries;sinks;graph;rev=field "revision" f;
       gaps=strings "gaps" f @ List.map ((^) "unresolved: ") absent}

(* BFS stores shared reversed prefixes, with deterministic tie breaking. *)
let search d avoid starts targets =
  let q=Queue.create () and seen=Hashtbl.create 32 in
  let push prev n =
    if Some n <> avoid && not (Hashtbl.mem seen n) then
      (Hashtbl.add seen n (); Queue.add (n,n::prev) q) in
  List.iter (push []) starts;
  let rec loop () = match Queue.take_opt q with
    | None -> None
    | Some (n,p) when List.mem n targets -> Some (List.rev p)
    | Some (n,p) -> List.iter (push p) (Option.value ~default:[] (M.find_opt n d.graph)); loop ()
  in loop (), seen

let path d avoid start targets = fst (search d avoid [start] targets)

(* Cover callers as well as writes: an unregistered caller can share the
   last few hops of a perfectly legitimate path. Two full walks suffice. *)
let unowned_call (Raw d) effects =
  let reverse = M.fold (fun src destinations graph ->
    List.fold_left (fun g dst ->
      M.update dst (fun xs -> Some (src :: Option.value ~default:[] xs)) g)
      graph destinations) d.graph M.empty in
  let _,owned = search d None d.entries [] in
  let _,writers = search {d with graph=reverse} None effects [] in
  fun src dst -> not (Hashtbl.mem owned src) && Hashtbl.mem writers dst

let verify (Raw d) =
  let issues=ref (List.map (fun g -> Gap g) d.gaps) in
  let require n targets =
    if d.gaps=[] && path d None n targets=None then
      issues:=Missing n :: !issues in
  List.iter (fun n ->
    Option.iter (fun p -> issues:=Bypass p :: !issues) (path d (Some d.gate) n d.sinks);
    require n [d.gate]) d.entries;
  require d.gate d.sinks;
  match List.rev !issues with [] -> Ok (Verified d) | xs -> Error xs

(* Memory is supplied by the caller. "confirmed" is an input label, not authentication. *)
let context (Verified d) memory =
  let records=List.fold_left (fun m x ->
    fields ["id";"cap";"revision";"state";"requires";"text"] x;
    let id=field "id" x in
    if M.mem id m then failwith "duplicate memory";
    M.add id x m) M.empty (to_list memory) in
  let rejected=ref S.empty and done_ids=ref S.empty and output=ref [] in
  let rec visit stack id =
    if S.mem id stack || S.mem id !rejected then false
    else if S.mem id !done_ids then true
    else match M.find_opt id records with
    | Some x when field "cap" x=d.cap && field "revision" x=d.rev &&
                  field "state" x="confirmed" &&
                  List.for_all (visit (S.add id stack)) (strings "requires" x) ->
        done_ids:=S.add id !done_ids;
        output:=`Assoc ["id",`String id;"text",`String (field "text" x)]:: !output; true
    | _ -> rejected:=S.add id !rejected; false in
  M.iter (fun id _ -> ignore (visit S.empty id)) records;
  `Assoc ["cap",`String d.cap;"revision",`String d.rev;"provider",`String d.gate;
          "memory",`List (List.rev !output);"excluded",`Int (M.cardinal records - S.cardinal !done_ids)]
