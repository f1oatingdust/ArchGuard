type raw
type verified
type 'a snapshot
type issue = Bypass of string list | Missing of string | Gap of string
val load : Yojson.Basic.t -> Yojson.Basic.t -> raw snapshot
val verify : raw snapshot -> (verified snapshot, issue list) result
val context : verified snapshot -> Yojson.Basic.t -> Yojson.Basic.t
