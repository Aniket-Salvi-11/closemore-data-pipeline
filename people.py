"""people.py -- names, people and the "which one?" choices (split from server.py, unchanged).

Lettered lists (A, B, ...) when a name matches several people, labels with e-mail and role, the person key column,
private user columns, and the follow-up suggestions after a person overview.
The functions that READ the database for this (_candidate_profiles, _person_everything, _disambiguate) stay in
server.py: every per-user database read is kept there, next to the RBAC code.
"""

import answer_text
import copilot_rbac as rbac
import difflib
import entity_lookup
import re
import session_logger
import session_store
import sql_templates
from decimal import Decimal
from types import SimpleNamespace

from config import log
from turn_state import _set_pending, _turn_choice_prompt, _turn_choices, _turn_key, _turn_letter_table, _turn_people


_PRONOUNS = re.compile(r"\b(their|them|they|these people|those people|all of them|each of them|everyone|everybody)\b", re.I)
_LETTER_LIST = r"[A-Z](?:\s*(?:,|&|/|\band\b)\s*[A-Z])*"


def _read_letter_refs(key, question):
    """After an answer with letters (A = Aman Kapoor, H = Priya Nair): "show deals of A, H" / "their deals" mean exactly
    those people (by saved ID, so two people with one name never mix). Returns None when the question has no such
    reference. Only letters from the saved list count; a letter that was not offered is left as normal text."""
    if not key:
        return None
    people, from_last = session_store.get_people(key)
    table = session_store.get_letters(key) or []
    if not people and not table:
        return None
    by_letter = {p["letter"]: p for p in table}
    by_letter.update({p["letter"]: p for p in people or []})
    spans = []
    for m in re.finditer(rf"(?<![\w'’-])({_LETTER_LIST})(?![\w'’-])", question):    # capital letters: "A, H", "B"
        letters = re.findall(r"[A-Z]", m.group(1))
        if m.start() == 0 and len(letters) == 1 and re.match(r"[A-Z]\s+[a-z]", question):   # "A deal list ..." = the word
            continue
        if letters == ["I"] and not re.search(r"\b(?:of|for|about|on|from|to|with)\s+I\b", question):     # "can I ..."
            continue
        if all(l in by_letter for l in letters):
            spans.append((m.start(), m.end(), letters))
    for m in re.finditer(r"\b(?:of|for|about|on|from|to|with)\s+([a-z](?:\s*(?:,|&|/|\band\b)\s*[a-z])*)(?![\w'’-])", question):
        letters = [l.upper() for l in re.findall(r"\b[a-z]\b", m.group(1))]   # "deals of a, h" (lower case after "of")
        if letters and all(l in by_letter for l in letters) and not any(a <= m.start(1) < b for a, b, _ in spans):
            if not (len(letters) == 1 and letters[0] == "A" and re.search(r"\b(?:of|for|about|on|from|to|with)\s+a\s+\w", question)):  # "for a deal"
                spans.append((m.start(1), m.end(1), letters))
    chosen_letters = []
    for _a, _b, ls in sorted(spans):
        chosen_letters += [l for l in ls if l not in chosen_letters]
    pronoun = None
    if not chosen_letters:
        unknown = re.search(r"\b(?:of|for|about|on|from|to|with)\s+([B-HJ-Z])(?=\s*(?:[,.?!&/]|\band\b|$))", question.strip())
        if unknown and unknown.group(1) not in by_letter:             # a letter that is not in the list: say so, do not guess
            offered = sorted(by_letter)
            return SimpleNamespace(error=f"There is no {unknown.group(1)} in the last list. Please choose from "
                                         f"{offered[0]} to {offered[-1]}, or type the full name.")
        pronoun = _PRONOUNS.search(question) if (from_last and people) else None
        if not pronoun:
            return None
        chosen_letters = [p["letter"] for p in people]
    chosen = [by_letter[l] for l in chosen_letters]
    entities = [_entity_from_dict(p["entity"]) for p in chosen if p.get("entity")]
    if len(entities) != len(chosen):
        return None
    names = [e.display for e in entities]
    phrase = names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"
    if pronoun:
        poss = pronoun.group(1).lower() == "their"
        text = question[:pronoun.start()] + (f"{phrase}'s" if poss else phrase) + question[pronoun.end():]
        template = question[:pronoun.start()] + (f"{names[0]}'s" if poss else names[0]) + question[pronoun.end():]
    else:
        text, template = question, question
        for a, b, _ls in sorted(spans, reverse=True):
            text = text[:a] + phrase + text[b:]
            template = template[:a] + names[0] + template[b:]
    if len(chosen) == 1:
        note = f"Showing results for {chosen[0]['name']}" + (f" ({chosen[0]['label']})." if chosen[0].get("label") else ".")
    else:
        dup = [p["name"] for p in chosen]
        note = f"Showing results for {len(chosen)} {_noun(entities)}: " + ", ".join(
            f"{p['letter']} = {p['name']}" + (f" ({p['label']})" if dup.count(p["name"]) > 1 and p.get("label") else "")
            for p in chosen) + "."
    session_logger.log_event("letters", question=question, letters=chosen_letters, pronoun=bool(pronoun))
    return SimpleNamespace(question=text, template=template.lower(), entities=entities, people=chosen, note=note)


def _remember_ambiguity(key, question, route, typed, candidates):
    if key and candidates:
        _set_pending(key, {"question": question, "route": route, "typed": typed,
                                        "candidates": [_entity_dict(c) for c in candidates]})



def _lookup_result(status, message, candidates=None, typed=None):
    session_logger.log_event("sql_result", status=status, model_calls=0, db_runs=0, rows=0, error=None, sql=None, message=message)
    session_logger.note(sql_status=status, sql_model_calls=0, sql_db_runs=0)
    return {"status": status, "message": message, "sql": None, "columns": [], "rows": [], "error": None, "calls": 0, "runs": 0,
            "candidates": list(candidates or []), "typed": typed}


# ---------------------------------------------------------------- Phase 4C: pinned names and "me"
def _self_entity():
    """The person ASKING, from the identity RBAC already set for this request (never from a typed name)."""
    user = rbac.request_user()
    if user is None or not getattr(user, "user_id", None):
        return None
    try:
        name = (rbac.scope_info(user) or {}).get("name") or ""
    except Exception:
        name = ""
    return entity_lookup.Entity("user", str(user.user_id), name or "you", detail="the person asking")


def _self_facts(me):
    q = me.id.replace("'", "''")
    return (f'- "I", "me", "my", "mine" in the question mean the person asking ({me.display}): "users"."User_ID" = \'{q}\'. '
            f'Their deals are deals they own ("deals"."Owner_ID" = \'{q}\') OR deals where they are on the deal team '
            f'("deal_team_members"."User_ID" = \'{q}\', joined on "Deal_ID"). If the question says "own", use only Owner_ID; '
            f'if it says deal team or "part of", use only deal_team_members.')


def _is_scoped(entity_id=None):
    """True when this user sees only part of the CRM (not full view) and the answer is not about themself:
    counts and totals then describe only the deals they can see, and the text must say so."""
    user = rbac.request_user()
    if user is None or getattr(user, "is_full_view", True):
        return False
    return not (entity_id and str(entity_id) == str(getattr(user, "user_id", "")))


def _norm_name(text):
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _pinned_for(person_text, kinds, pinned):
    """Pinned entities (from the understander or a "which one?" answer) that fit a template's captured person."""
    typed = _norm_name(person_text)
    parts = [p for p in re.split(r"\s*(?:,|&|\band\b)\s*", typed) if p]
    if len(parts) > 1:                             # "aman and neha rao": every part must fit a pinned entity
        def fits(part, e):                         # every word of the part fits a word of the name (typos allowed)
            n = _norm_name(e.display)
            if part in n or n in part:
                return True
            words = n.split()
            return all(any(difflib.SequenceMatcher(None, w, x).ratio() >= 0.75 for x in words) for w in part.split())
        out = [e for e in pinned if e.kind in kinds and any(fits(p, e) for p in parts)]
        return out if out and all(any(fits(p, e) for e in out) for p in parts) else []
    out = [e for e in pinned if e.kind in kinds and typed and
           (typed in _norm_name(e.display) or _norm_name(e.display) in typed
            or difflib.SequenceMatcher(None, typed, _norm_name(e.display)).ratio() >= 0.8)]   # "priya nar" ~ "Priya Nair"
    shown = {e.display for e in out}
    return out if len(shown) == 1 else []          # several different people: let the normal lookup decide


def _in_list(sql, entities):
    """"all of them": the template's  = '<id>'  becomes  IN ('<id1>', '<id2>' ...)."""
    first = sql_templates.lit(entities[0].id)
    return sql.replace(f"= {first}", "IN (" + ", ".join(sql_templates.lit(e.id) for e in entities) + ")")


LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"               # one letter per person in a "which one?" list (A-Z; "I" only counts as a letter in clear places)
PERSON_KEY = "Person_ID"                          # extra column added to multi-person template SQL; shown as the "Person" letter
_PERSON_KEY_SQL = {"deals_by_owner": 'd."Owner_ID"', "tasks_by_user": 't."Assigned_To"', "person_overview": 'u."User_ID"'}


def _short_label(label):
    """"Sales rep · Indore · 3 deals" -> "Sales rep · Indore" (the key above a table does not need the count)."""
    return re.sub(r"\s·\s\d+\s+deals?$", "", str(label or "")).strip()


def _letters_for(n):
    """A..Z, then plain numbers (they cannot be typed as a letter, but no person is ever dropped)."""
    return [LETTERS[i] if i < len(LETTERS) else str(i + 1) for i in range(n)]


def _set_people(entities, labels=None, letters=None):
    """Several people in one answer: give each a letter (kept from the "which one?" list when there was one)."""
    if len(entities) < 2:
        _turn_people.set(None)
        return
    labels = list(labels or [""] * len(entities))
    letters = list(letters or _letters_for(len(entities)))
    _turn_people.set([{"letter": l, "id": str(e.id), "name": e.display, "label": _short_label(lab), "kind": e.kind,
                       "entity": _entity_dict(e)} for e, lab, l in zip(entities, labels, letters)])
    if _turn_letter_table.get() is None:          # a fresh list without a "which one?" before it ("all Priya Nair")
        _turn_letter_table.set([dict(p) for p in _turn_people.get()])


def _people_more(key):
    """3: the choices from the same list that are NOT in this answer (the frontend's faded "+N more" chips)."""
    shown = _turn_people.get()
    if not shown:
        return None
    table = _turn_letter_table.get() or (session_store.get_letters(key) if key else None) or []
    ids = {p["id"] for p in shown}
    rest = [{"letter": p["letter"], "name": p["name"], "label": p.get("label", ""), "kind": p.get("kind", "user")}
            for p in table if p["id"] not in ids]
    return rest or None


def _people_key():
    people = _turn_people.get()
    return [{"letter": p["letter"], "name": p["name"], "label": p["label"], "kind": p.get("kind", "user")} for p in people] if people else None


def _people_phrase(entities, every=False, typed=None):
    """"all 2 people named Priya Nair" / "2 people: A = Aman Kapoor, C = Aman Shah"."""
    names = {_norm_name(e.display) for e in entities}
    if len(names) == 1:
        return f"{'all ' if every else ''}{len(entities)} {_noun(entities)} named {entities[0].display}"
    people = _turn_people.get() or []
    noun = _noun(entities)
    if every and typed and "," not in str(typed):
        return f"all {len(entities)} {noun} named {' '.join(w.capitalize() for w in str(typed).split())}"
    if people:
        names = [p["name"] for p in people]
        return f"{len(entities)} {noun}: " + ", ".join(
            f"{p['letter']} = {p['name']}" + (f" ({p['label']})" if names.count(p["name"]) > 1 and p.get("label") else "")
            for p in people)
    return f"{len(entities)} {noun}: " + ", ".join(e.display for e in entities)


def _with_person_key(sql, template):
    """Multi-person template: also select the person's ID so each row can show its letter."""
    col = _PERSON_KEY_SQL.get(template)
    if not col or not _turn_people.get() or not sql.lstrip().upper().startswith("SELECT "):
        return sql
    head, rest = sql.split(" ", 1)
    return f'{head} {col} AS "{PERSON_KEY}", {rest}'


def _friendly_roles(columns, rows):
    """Role codes (Sales_Rep) -> the names used everywhere else (Sales rep). Display only."""
    names = getattr(rbac, "ROLE_LABELS", None) or {c: c.replace("_", " ").capitalize()
                                                    for c in ("System_Admin", "Admin", "Sales_Admin", "Executive", "Sales_Rep")}
    idx = [i for i, c in enumerate(columns) if str(c).lower() == "role"]
    if not idx or not names or not rows:
        return columns, rows
    return columns, [[(names.get(v, v) if i in idx and isinstance(v, str) else v) for i, v in enumerate(r)] for r in rows]


def _for_display(columns, rows):
    return _label_people(*_friendly_roles(columns, rows))


def _label_people(columns, rows):
    """Several people / deals in one answer: the column holding their IDs becomes a first column with their letters
    ("Person", "Deal", "Contact" ...), one per kind with two or more matches. Display only: the data is the same."""
    people = _turn_people.get()
    if not people or not rows:
        return columns, rows
    cols, data = [str(c) for c in columns], [list(r) for r in rows]
    added = []
    for kind in ("user", "contact", "deal", "product"):
        mine = [p for p in people if p.get("kind", "user") == kind]
        if len(mine) < 2:
            continue
        by_id = {p["id"]: p["letter"] for p in mine}
        def fits(i):
            vals = [r[i] for r in data if r[i] is not None]
            return bool(vals) and all(str(v) in by_id for v in vals)
        preferred = [i for i, c in enumerate(cols) if c.lower() in {x.lower() for x in _LETTER_ID_COLUMNS[kind]}]
        idx = next((i for i in preferred if fits(i)), None)
        if idx is None:
            idx = next((i for i in range(len(cols)) if fits(i)), None)
        if idx is None:
            continue
        added.append((_LETTER_COLUMNS[kind], [by_id.get(str(r[idx])) if r[idx] is not None else None for r in data]))
        cols = [c for i, c in enumerate(cols) if i != idx]
        data = [[v for i, v in enumerate(r) if i != idx] for r in data]
    if not added:
        return columns, rows
    return ([name for name, _ in added] + cols,
            [[vals[j] for _, vals in added] + r for j, r in enumerate(data)])


def _required_ids(entities):
    return [str(e.id) for e in entities or () if getattr(e, "id", None)]


def _id_problem(sql, entities):
    """C2: when people / deals were chosen, the SQL must filter by their exact IDs (never by names)."""
    ids = _required_ids(entities)
    missing = [i for i in ids if f"'{i}'" not in (sql or "")]
    if not missing:
        return None
    names = {str(e.id): e.display for e in entities}
    return ("The query must filter by these exact IDs, which the user chose: "
            + ", ".join(f"'{i}' ({names.get(i, '')})" for i in missing) + ". Use the ID column, not the name.")


def _with_id_column(sql, entities):
    """A: several chosen people / deals -> the column the SQL filters their IDs on is also SELECTed, so every row
    carries the ID and gets its letter (A, H ...). Added by code, whatever the model wrote. Unchanged when the query
    groups or aggregates (one row would stand for several people), or when the column is already selected."""
    ids = set(_required_ids(entities))
    if len(ids) < 2 or not sql:
        return sql
    try:
        import sqlglot
        from sqlglot import exp
        tree = sqlglot.parse_one(sql, read="postgres")
        if not isinstance(tree, exp.Select) or tree.args.get("group") or tree.args.get("where") is None:
            return sql
        if any(isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star)) for p in tree.expressions):
            return sql
        if any(p.find(exp.AggFunc) for p in tree.expressions):
            return sql
        seen = {}
        for node in tree.args["where"].find_all(exp.In, exp.EQ):
            if isinstance(node, exp.In):
                col, lits = node.this, node.expressions
            else:
                col, lits = (node.this, [node.expression]) if isinstance(node.this, exp.Column) else (node.expression, [node.this])
            if not isinstance(col, exp.Column):
                continue
            vals = {l.this for l in lits if isinstance(l, exp.Literal) and l.is_string}
            if vals and vals <= ids:
                key = col.sql(dialect="postgres")
                seen.setdefault(key, [col, set()])[1].update(vals)
        cands = [c for c, vals in seen.values() if len(vals) >= 2]
        if not cands:
            return sql
        col = cands[0]
        if any((p.alias_or_name or "").lower() == col.name.lower() for p in tree.expressions):
            return sql
        tree.set("expressions", [exp.alias_(col.copy(), col.name, quoted=True)] + list(tree.expressions))
        new_sql = tree.sql(dialect="postgres")
        session_logger.log_event("id_column_added", column=col.name)
        return new_sql
    except Exception as e:                       # a display aid only: never fail the question because of it
        log.info(f"could not add the ID column ({e.__class__.__name__})")
        return sql


def _entity_dict(e):
    return {"kind": e.kind, "id": e.id, "display": e.display, "detail": e.detail, "first": e.first, "last": e.last}


def _entity_from_dict(d):
    return entity_lookup.Entity(d.get("kind", "user"), str(d.get("id")), d.get("display", ""), d.get("first", ""),
                                d.get("last", ""), d.get("detail", ""))



def _month(v):
    """"2026-03-31" / date -> "Mar 2026"."""
    m = re.match(r"(\d{4})-(\d{2})", str(v or ""))
    if not m:
        return ""
    return ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][int(m.group(2)) - 1] + f" {m.group(1)}"


def _choice_label(c, prof):
    p = prof.get(c.id) or {}
    if c.kind == "contact":
        org = p.get("organization_name") or (c.detail or "").split(",")[0].strip()
        ctype = str(p.get("contact_type") or "").strip()
        return " · ".join(x for x in ("Contact", str(org or "").strip(), ctype) if x)
    if c.kind == "deal":
        value = p.get("deal_value")
        parts = [str(p.get("current_stage") or "").strip(),
                 answer_text.fmt_number(float(value)) if isinstance(value, (int, float, Decimal)) else "",
                 str(p.get("owner") or "").strip(), _month(p.get("expected_close_date"))]
        return " · ".join(x for x in parts if x) or "Deal"
    if c.kind != "user":
        return c.kind.capitalize()
    role = p.get("role") or ((c.detail or "").split(",")[-1].strip() if c.detail else "")
    role = getattr(rbac, "ROLE_LABELS", {}).get(role) or str(role).replace("_", " ").strip().capitalize() or "User"
    region = (p.get("region") or "").strip() or "no region"
    n = p.get("deals")
    return f"{role} · {region}" + (f" · {n} deal{'s' if n != 1 else ''}" if n is not None else "")


def _tie_breakers(c, prof):
    """Extra details, in order, for two matches whose labels are still identical. The ID tail is the last resort."""
    p = prof.get(c.id) or {}
    out = []
    if c.kind == "user":
        out.append(next((x.strip() for x in (c.detail or "").split(",") if "@" in x), ""))
    elif c.kind == "deal":
        out += [str(p.get("region") or "").strip(), (f"created {str(p.get('created_at'))[:10]}" if p.get("created_at") else "")]
    elif c.kind == "contact":
        out.append(str(p.get("email") or "").strip())
    out.append(f"ID …{str(c.id)[-4:]}")
    return [x for x in out if x]


def _labels(candidates, prof):
    labels = [_choice_label(c, prof) for c in candidates]
    extras = [_tie_breakers(c, prof) for c in candidates]
    for _step in range(4):                        # add one more detail at a time, only where labels still clash
        keys = [(_norm_name(c.display), l) for c, l in zip(candidates, labels)]   # a different full name already tells them apart
        clash = [i for i in range(len(labels)) if keys.count(keys[i]) > 1]
        if not clash:
            break
        for i in clash:
            if extras[i]:
                labels[i] = f"{labels[i]} · {extras[i].pop(0)}"
    return labels


_KIND_NOUNS = {"user": "people", "contact": "people", "deal": "deals", "product": "products", "company": "companies"}
_LETTER_COLUMNS = {"user": "Person", "contact": "Contact", "deal": "Deal", "product": "Product"}
_LETTER_ID_COLUMNS = {"user": (PERSON_KEY, "Owner_ID", "User_ID", "Assigned_To"), "contact": ("Contact_ID", "Associated_Contact_ID"),
                      "deal": ("Deal_ID",), "product": ("Product_ID",)}


def _noun(cands):
    """"people" / "deals" / "products" / "matches" (mixed kinds) for "I found 3 ... named X"."""
    nouns = {_KIND_NOUNS.get(c.kind, "matches") for c in cands}
    return nouns.pop() if len(nouns) == 1 else "matches"


MAX_CHOICES = 20                                  # more matches than this: ask for the last name instead of listing


def _wants_every(question, typed):
    """"show all Priya Nair data" / "every Priya Nair" -> every person with that name. "Priya Nair all data" is not."""
    t = _norm_name(typed)
    if not t:
        return False
    filler = r"(?:\s+(?:of|the|users?|people|persons?|named|called|those|these|with|name|employees?|reps?))*"
    return bool(re.search(rf"\b(?:all|every|each|both){filler}\s+{re.escape(t)}s?\b", _norm_name(question)))



def _group_name(cands, typed):
    """Heading for matches with different full names: their shared first name ("prya" -> "Priya"), else what was typed."""
    if cands and all(c.kind in ("user", "contact") for c in cands):
        firsts = {(c.first or c.display.split()[0]).strip().lower() for c in cands if (c.first or c.display)}
        if len(firsts) == 1:
            return next(iter(firsts)).capitalize()
    return " ".join(w.capitalize() for w in str(typed).split())


def _pending_candidates(groups, letters):
    out, k = [], 0
    for gi, g in enumerate(groups):
        for c, l in zip(g.cands, g.plain):
            out.append(dict(_entity_dict(c), detail=f"{c.detail}, {l}", label=l, letter=letters[k], group=gi,
                            deals=(g.prof.get(c.id) or {}).get("deals")))
            k += 1
    return out


def _too_many(g, question):
    """More matches than we list: ask for more of the name (people: the last name)."""
    full = list(dict.fromkeys(c.display for c in g.cands))
    hint = "the last name" if g.noun == "people" else "more of the name"
    msg = (f"I found {len(g.cands)} {g.noun} named {g.named}. Please add {hint}"
           + (f", e.g. {', '.join(full[:8])}." if g.mixed else (", or their role or region." if g.noun == "people" else ".")))
    if g.mixed:
        pattern = re.compile(re.escape(str(g.typed)), re.I)
        _turn_choices.set([{"label": f, "value": pattern.sub(f, question, count=1) if pattern.search(question) else f"{question} {f}"}
                           for f in full[:8]])
    session_logger.log_event("disambiguation", typed=g.typed, decided="too many", count=len(g.cands))
    return SimpleNamespace(ask=msg, candidates=[])          # nothing pending: the reply is a new question with the full name


def _ask_one(g, question, route):
    left = g.cands
    if len(left) > MAX_CHOICES:                  # too many to list: ask for the full name instead
        return _too_many(g, question)
    letters = LETTERS[:len(left)]
    say = ", ".join(letters[:-1]) + f" or {letters[-1]}"
    several = ' or both' if len(left) == 2 else f', several like "{letters[0]}, {letters[-1]}", or all'
    msg = (f"I found {len(left)} {g.noun} named {g.named}:\n" + "\n".join(f"{L}. {l}" for L, l in zip(letters, g.labels))
           + f"\n\nWhich one? Reply {say}{several}.")
    _turn_choice_prompt.set(f"I found {len(left)} {g.noun} named {g.named}. Which one?")
    _turn_choices.set([{"label": f"{L}. {l}", "value": L, "kind": "option", "letter": L} for L, l in zip(letters, g.labels)]
                      + [{"label": "Both" if len(left) == 2 else f"All {len(left)}", "value": "all", "kind": "all"}])
    key = _turn_key.get()
    if key:
        _set_pending(key, {"question": question, "route": route, "typed": g.typed, "groups": [g.named],
                                        "candidates": _pending_candidates([g], letters)})
    session_logger.log_event("disambiguation", typed=g.typed, decided="ask", count=len(left))
    return SimpleNamespace(ask=msg, candidates=left)


def _ask_step_by_step(groups, question, route):
    """More than MAX_CHOICES matches over several names ("Aman, Priya and Meera" = 11): ask name by name, each with its own
    short lettered list, keep every pick, and answer for all of them at the end."""
    res = _ask_one(groups[0], question, route)
    key = _turn_key.get()
    n = len(groups)
    if key:
        pend = session_store.pop_pending(key)
        if pend:
            pend.update(others=[], queue=[{"named": g.named, "typed": g.typed, "noun": g.noun, "labels": list(g.labels),
                                "candidates": _pending_candidates([g], LETTERS[:len(g.cands)])} for g in groups[1:]],
                        done=[], steps=n, step=1)
            _set_pending(key, pend)
    _turn_choice_prompt.set(f"(1 of {n}) " + (_turn_choice_prompt.get() or ""))
    session_logger.log_event("disambiguation", typed=[g.typed for g in groups], decided="step by step", count=sum(len(g.cands) for g in groups))
    return SimpleNamespace(ask=f"You named {n} people with many matches, so I'll ask one name at a time.\n\n(1 of {n}) " + res.ask,
                           candidates=res.candidates)


def _ask_next_step(key, pend, picked, others=()):
    """Next name in a step-by-step question: the picks so far are kept, the next name gets its own lettered list."""
    queue = list(pend.get("queue") or [])
    nxt = queue.pop(0)
    done = (pend.get("done") or []) + picked
    cands = nxt["candidates"]
    letters = [c["letter"] for c in cands]
    say = ", ".join(letters[:-1]) + f" or {letters[-1]}" if len(letters) > 1 else letters[0]
    several = ' or both' if len(cands) == 2 else f', several like "{letters[0]}, {letters[-1]}", or all'
    step, steps = (pend.get("step") or 1) + 1, pend.get("steps") or 1
    msg = (f"(" f"{step} of {steps}) I found {len(cands)} {nxt['noun']} named {nxt['named']}:\n"
           + "\n".join(f"{L}. {l}" for L, l in zip(letters, nxt["labels"])) + f"\n\nWhich one? Reply {say}{several}.")
    _turn_choice_prompt.set(f"({step} of {steps}) I found {len(cands)} {nxt['noun']} named {nxt['named']}. Which one?")
    _turn_choices.set([{"label": f"{L}. {l}", "value": L, "kind": "option", "letter": L} for L, l in zip(letters, nxt["labels"])]
                      + [{"label": "Both" if len(cands) == 2 else f"All {len(cands)}", "value": "all", "kind": "all"}])
    _set_pending(key, {"question": pend["question"], "route": pend.get("route") or "SQL", "typed": nxt["typed"],
                                    "groups": [nxt["named"]], "candidates": cands, "queue": queue, "done": done,
                                    "others": (pend.get("others") or []) + list(others), "steps": steps, "step": step,
                                    "split": pend.get("split")})
    session_logger.log_event("clarification", typed=nxt["typed"], chosen="step", step=step)
    return SimpleNamespace(route=pend.get("route") or "SQL", ask=msg)


def _ask_groups(groups, question, route):
    """Two or more unclear names in one question ("Aman and Priya"): ONE list, letters running across all names."""
    if len(groups) == 1:
        return _ask_one(groups[0], question, route)
    total = sum(len(g.cands) for g in groups)
    if total > MAX_CHOICES:                      # too many letters for one list: ask one name at a time
        if any(len(g.cands) > MAX_CHOICES for g in groups):
            return _too_many(max(groups, key=lambda g: len(g.cands)), question)
        return _ask_step_by_step(groups, question, route)
    letters = LETTERS[:total]
    lines, choices, k = [], [], 0
    for g in groups:
        lines.append(f"\n{g.named}")
        for l in g.labels:
            lines.append(f"{letters[k]}. {l}")
            choices.append({"label": f"{letters[k]}. {l}", "value": letters[k], "kind": "option", "letter": letters[k],
                            "group": g.named})
            k += 1
    firsts = [LETTERS[sum(len(x.cands) for x in groups[:i])] for i in range(len(groups))]
    msg = (f"I found several matches for {len(groups)} names:\n" + "\n".join(lines)
           + f"\n\nWhich ones? Reply with at least one letter for each name, like \"{', '.join(firsts)}\", or all.")
    _turn_choice_prompt.set(f"I found several matches for {len(groups)} names. Which ones?")
    _turn_choices.set(choices + [{"label": f"All {total}", "value": "all", "kind": "all"}])
    key = _turn_key.get()
    if key:
        _set_pending(key, {"question": question, "route": route, "typed": ", ".join(g.typed for g in groups),
                                        "groups": [g.named for g in groups], "candidates": _pending_candidates(groups, letters)})
    session_logger.log_event("disambiguation", typed=[g.typed for g in groups], decided="ask", count=total)
    return SimpleNamespace(ask=msg, candidates=[c for g in groups for c in g.cands])


PRIVATE_USER_COLUMNS = {"phone_number", "mobile_number", "residential_address"}   # colleagues' personal details


def _full_view():
    user = rbac.request_user()
    return user is None or bool(getattr(user, "is_full_view", True))


def _drop_private(res):
    """Users without full view never get colleagues' home address or personal phone numbers (any SQL, any route)."""
    if _full_view() or not res or not res.get("columns"):
        return res
    keep = [i for i, c in enumerate(res["columns"]) if str(c).lower() not in PRIVATE_USER_COLUMNS]
    if len(keep) < len(res["columns"]) and keep:
        session_logger.log_event("private_columns_hidden", columns=[c for c in res["columns"] if str(c).lower() in PRIVATE_USER_COLUMNS])
        res["columns"] = [res["columns"][i] for i in keep]
        res["rows"] = [tuple(r[i] for i in keep) for r in res["rows"]]
    return res


_ALL_DATA = re.compile(r"\b(?:all|complete|full|entire|whole)\s+(?:the\s+)?(?:data|details|info|information|profile)\b|\beverything\b", re.I)


def _wants_all_data(question):
    return bool(_ALL_DATA.search(question or ""))



def _followups_for_overview(people):
    """Partial answer (an overview): offer the parts that were not shown, as clickable follow-up questions."""
    lettered = _turn_people.get()
    if len(people) > 1 and lettered:              # several people: name them by letter, so the button covers all of them
        letters = ", ".join(p["letter"] for p in lettered)
        return [{"label": "Show their deals", "value": f"Show deals of {letters}", "kind": "followup", "action": "deals"},
                {"label": "Show their contacts", "value": f"Show contacts of {letters}", "kind": "followup", "action": "contacts"},
                {"label": "Show everything", "value": f"Show everything about {letters}", "kind": "followup", "action": "everything"}]
    target = f"all {people[0].display}" if len(people) > 1 else people[0].display
    return [{"label": "Show their deals", "value": f"show {target} deals data"},
            {"label": "Show their contacts", "value": f"show contacts of {target}"},
            {"label": "Show everything", "value": f"show all data of {target}"}]


def _ambiguity_message(typed, candidates):
    labels = list(dict.fromkeys(entity_lookup.label_with_detail(c) for c in candidates))
    hint = " You can answer with the e-mail address." if any("@" in l for l in labels) else ""
    return f'I found more than one match for "{typed}": ' + "; ".join(labels) + f". Which one did you mean?{hint}"
