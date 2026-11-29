"""Source indexing and independent evidence reviews."""

import hashlib
import io
import json
from pathlib import Path

from pypdf import PdfReader


def normal(text):
    return " ".join(text.split())


def chunks(text, size=4500):
    remaining = normal(text)
    while len(remaining) > size:
        split = remaining.rfind(" ", 0, size)
        split = split if split > 0 else size
        yield remaining[:split]
        remaining = remaining[split:].lstrip()
    if remaining:
        yield remaining


def index_source(path, source_id, kind):
    content = path.read_bytes()
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        pages = [page.extract_text() or "" for page in PdfReader(io.BytesIO(content)).pages]
    elif suffix in {".txt", ".md"}:
        pages = content.decode("utf-8").split("\f")
    else:
        raise ValueError(f"unsupported document format: {path.name}")
    segments = {}
    missing = []
    for page, raw in enumerate(pages, 1):
        parts = list(chunks(raw))
        if not parts:
            missing.append(page)
        for part, body in enumerate(parts, 1):
            key = f"{source_id}:p{page}:s{part}"
            segments[key] = {"page": page, "text": body}
    return ({
        "id": source_id, "kind": kind, "file": path.name,
        "sha256": hashlib.sha256(content).hexdigest(), "pages": len(pages),
        "pages_without_text": missing, "segments": list(segments),
    }, segments)


def field(record, name, kind=str):
    if not isinstance(record, dict):
        raise ValueError(f"expected an object with field {name!r}")
    value = record.get(name)
    if not isinstance(value, kind) or (kind is str and not value.strip()):
        raise ValueError(f"invalid or missing field {name!r}")
    return value


def evidence(record, allowed):
    refs = field(record, "evidence", list)
    if not refs:
        raise ValueError("evidence must cite at least one exact quote")
    out = []
    for ref in refs:
        key = field(ref, "segment")
        quote = normal(field(ref, "quote"))
        if key not in allowed or len(quote) < 12 or quote not in allowed[key]["text"]:
            raise ValueError(f"invalid evidence quote for {key!r}")
        out.append({"segment": key, "quote": quote})
    return out


def audit_segment(chat, question, paper, key, segment, allowed):
    data = {
        "question": question, "paper": paper, "segment": key, "text": segment["text"],
    }
    packet = chat("paper reader", (
        'Return {"findings": [{"claim":"...", "qualification":"...", '
        '"evidence":[{"segment":"...","quote":"..."}]}]}. Read the entire passage. '
        "Look for reaction scope, actual yields and their type, controls, failed examples, "
        "stereochemistry, and experimental limits. Return an empty list if nothing is relevant."
    ), data)
    findings = [{
        "claim": field(item, "claim"), "qualification": field(item, "qualification"),
        "evidence": evidence(item, allowed),
    } for item in field(packet, "findings", list)]

    result = chat("independent paper skeptic", (
        'Return {"assessment":"...", "missed_findings":[{"claim":"...", '
        '"qualification":"...", "evidence":[{"segment":"...","quote":"..."}]}], '
        '"verdicts":[{"finding":0, "status":"supported|qualified|contested", '
        '"reason":"...", "evidence":[{"segment":"...","quote":"..."}]}]}. '
        "Read the original passage independently. Check every finding, and find overlooked "
        "negative results or limits, including when the reader found nothing. "
        "Use the zero-based finding index. Distinguish author claims from demonstrated results."
    ), {**data, "findings": findings})
    verdicts = []
    seen = set()
    for item in field(result, "verdicts", list):
        index = field(item, "finding", int)
        status = field(item, "status")
        if type(index) is not int or not 0 <= index < len(findings) or index in seen:
            raise ValueError(f"invalid or duplicate finding index in {key}")
        if status not in {"supported", "qualified", "contested"}:
            raise ValueError(f"invalid skeptic verdict in {key}")
        seen.add(index)
        verdicts.append({
            "finding": index, "status": status, "reason": field(item, "reason"),
            "evidence": evidence(item, allowed),
        })
    if len(seen) != len(findings):
        raise ValueError(f"skeptic skipped findings in {key}")
    missed = [{
        "claim": field(item, "claim"), "qualification": field(item, "qualification"),
        "evidence": evidence(item, allowed),
    } for item in field(result, "missed_findings", list)]
    return {
        "segment": key, "findings": findings, "verdicts": verdicts,
        "assessment": field(result, "assessment"), "skeptic_only_findings": missed,
    }


def consult(chat, role, instruction, payload, max_chars):
    if len(json.dumps(payload, ensure_ascii=False)) > max_chars:
        raise ValueError(
            f"{role} evidence exceeds --council-chars; "
            "narrow the corpus or raise the limit for your model"
        )
    return chat(role, instruction, payload)


def verified_excerpts(reviews):
    allowed = {}
    excerpts = []
    for segment in reviews:
        if not (segment["findings"] or segment["skeptic_only_findings"]):
            continue
        excerpts.append(segment)
        for name in ("findings", "verdicts", "skeptic_only_findings"):
            for item in segment[name]:
                for ref in item["evidence"]:
                    allowed.setdefault(ref["segment"], set()).add(ref["quote"])
    return excerpts, allowed


def cite(item, allowed):
    refs = field(item, "evidence", list)
    if not refs:
        raise ValueError("evidence must cite at least one verified excerpt")
    accepted = []
    for ref in refs:
        key = field(ref, "segment")
        quote = normal(field(ref, "quote"))
        if quote not in allowed.get(key, ()):
            raise ValueError("citation was not present among the role's verified excerpts")
        accepted.append({"segment": key, "quote": quote})
    return accepted


def synthesize_paper(chat, question, paper, excerpts, allowed, max_chars):
    if not excerpts:
        return {"status": "no_relevant_text_evidence", "findings": []}
    result = consult(chat, "paper adjudicator", (
        'Return {"findings":[{"claim":"...", "status":"supported|limited|unresolved", '
        '"experimental_basis":"...", "limitation":"...", '
        '"evidence":[{"segment":"...","quote":"..."}]}]}. Reconcile the primary text '
        "with its supplements and adjudicate differences between reader and skeptic. "
        "Keep unresolved discrepancies visible and quote both sides when present. "
        "Preserve substrate, conditions, measurement or yield type, and controls wherever "
        "needed to interpret the result. An unresolved discrepancy stays unresolved when "
        "the supplied excerpts cannot settle it. Cite exact excerpt strings."
    ), {
        "question": question, "paper": paper["title"],
        "supplement_status": paper["supplement_status"],
        "sources": [{"id": item["id"], "kind": item["kind"]} for item in paper["sources"]],
        "reviews": excerpts,
    }, max_chars)
    findings = []
    for item in field(result, "findings", list):
        status = field(item, "status")
        if status not in {"supported", "limited", "unresolved"}:
            raise ValueError("invalid paper adjudicator finding status")
        findings.append({
            "status": status,
            **{key: field(item, key) for key in ("claim", "experimental_basis", "limitation")},
            "evidence": cite(item, allowed),
        })
    if not findings:
        raise ValueError("paper adjudicator omitted all verified findings")
    return {"status": "reviewed", "findings": findings}


def council(chat, question, papers, complete, max_chars):
    # The council receives verified excerpts alongside paper-level decisions.
    allowed = {}
    packets = []
    unresolved = set()
    for paper in papers:
        excerpts, local = verified_excerpts(paper["reviews"])
        allowed.update(local)
        for finding in paper["adjudication"]["findings"]:
            if finding["status"] == "unresolved":
                unresolved.update(ref["segment"] for ref in finding["evidence"])
        packets.append({
            "id": paper["id"], "title": paper["title"], "doi": paper["doi"],
            "adjudication": paper["adjudication"], "reviews": excerpts,
        })
    if not allowed:
        return []
    data = {"question": question, "complete": complete, "papers": packets}

    proposal = consult(chat, "innovation proposer", (
        'Return {"ideas": [{"claim":"...", "mechanistic_or_synthetic_rationale":"...", '
        '"closest_precedent":"...", "evidence":[{"segment":"...","quote":"..."}]}]}. '
        "Propose up to three concrete advances over the closest supplied work. Specify the actual "
        "difference in synthetic capability or mechanistic explanation. Return no ideas if there "
        "is no defensible candidate. Cite exact excerpt strings."
    ), data, max_chars)
    raw_ideas = field(proposal, "ideas", list)
    if len(raw_ideas) > 3:
        raise ValueError("proposer returned more than three ideas")
    ideas = [{
        "claim": field(item, "claim"),
        "mechanistic_or_synthetic_rationale": field(item, "mechanistic_or_synthetic_rationale"),
        "closest_precedent": field(item, "closest_precedent"),
        "evidence": cite(item, allowed),
    } for item in raw_ideas]
    if not ideas:
        return []
    for index, idea in enumerate(ideas):
        objection = consult(chat, "prior-art adversary", (
            'Return {"strongest_prior_art":"...", "counterargument":"...", '
            '"falsifier":"...", "priority_search_query":"...", "evidence":[{"segment":"...","quote":"..."}]}. '
            "Try to defeat this particular idea. Distinguish actual overlap in the supplied "
            "corpus from possible missing prior art. Name a concrete observation that would "
            "make the contribution collapse. Supply a targeted follow-up bibliographic search "
            "query for the nearest potential overlap. Cite exact excerpt strings."
        ), {**data, "idea": idea}, max_chars)
        challenge = {
            "strongest_prior_art": field(objection, "strongest_prior_art"),
            "counterargument": field(objection, "counterargument"),
            "falsifier": field(objection, "falsifier"),
            "priority_search_query": field(objection, "priority_search_query"),
            "evidence": cite(objection, allowed),
        }
        editor = consult(chat, "competitive manuscript reviewer", (
            'Return {"status":"advance|revise|reject", "reason":"...", '
            '"defensible_claim":"...", "comparison":"...", "decisive_validation":"...", '
            '"limits":"...", "evidence":[{"segment":"...","quote":"..."}]}. '
            "Adjudicate the claim and the challenge. Specify the strongest fair comparator, "
            "matched conditions, key outcome and the minimum decisive validation. State what "
            "remains unverified. Advance means prioritize for validation, not established novelty."
        ), {**data, "idea": idea, "challenge": challenge}, max_chars)
        status = field(editor, "status")
        if status not in {"advance", "revise", "reject"}:
            raise ValueError("invalid manuscript reviewer status")
        editor_evidence = cite(editor, allowed)
        flags = []
        if not complete:
            flags.append("incomplete_declared_sources")
        if any(ref["segment"] in unresolved for ref in (
            idea["evidence"] + challenge["evidence"] + editor_evidence
        )):
            flags.append("unresolved_cited_segment")
        idea["id"] = f"idea-{index + 1}"
        idea["challenge"] = challenge
        idea["editorial_review"] = {
            "model_status": status,
            "status": "revise" if status == "advance" and flags else status,
            "evidence_flags": flags,
            **{key: field(editor, key) for key in (
                "reason", "defensible_claim", "comparison", "decisive_validation", "limits",
            )},
            "evidence": editor_evidence,
        }
    return ideas


def review(manifest_path, chat, max_chars=50000):
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    question = field(manifest, "research_question")
    specs = field(manifest, "papers", list)
    if not specs:
        raise ValueError("manifest must include at least one paper")
    papers, all_segments, ids = [], {}, set()
    complete = True
    # Validate and index the entire corpus before making model calls.
    for spec in specs:
        paper_id = field(spec, "id")
        if ":" in paper_id or paper_id in ids:
            raise ValueError(f"paper ID must be unique and cannot contain a colon: {paper_id!r}")
        ids.add(paper_id)
        title = field(spec, "title")
        doi = field(spec, "doi") if "doi" in spec else None
        sources = [("main", field(spec, "main"))]
        supplements = field(spec, "supplements", list)
        for item in supplements:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("each supplement must be a path")
            sources.append(("supplement", item))
        supplement_status = field(spec, "supplement_status")
        if supplement_status not in {"provided", "none", "missing"}:
            raise ValueError(f"invalid supplement_status for {paper_id}")
        if (supplement_status == "provided" and not supplements) or (
            supplement_status == "none" and supplements
        ):
            raise ValueError(f"supplement_status conflicts with sources for {paper_id}")
        paper_complete = supplement_status != "missing"
        paper = {
            "id": paper_id, "title": title, "doi": doi, "sources": [],
            "supplement_status": supplement_status, "reviews": [],
        }
        for index, (kind, filename) in enumerate(sources):
            source, segments = index_source(
                manifest_path.parent / filename, f"{paper_id}:{index}", kind,
            )
            paper["sources"].append(source)
            all_segments.update(segments)
            paper_complete &= bool(segments) and not source["pages_without_text"]
        paper["all_declared_sources_have_text"] = paper_complete
        complete &= paper_complete
        papers.append(paper)
    for paper in papers:
        for source in paper["sources"]:
            for key in source["segments"]:
                segment = all_segments[key]
                paper["reviews"].append(audit_segment(
                    chat, question, paper["title"], key, segment, {key: segment},
                ))
        excerpts, allowed = verified_excerpts(paper["reviews"])
        paper["adjudication"] = synthesize_paper(
            chat, question, paper, excerpts, allowed, max_chars,
        )
    ideas = council(chat, question, papers, complete, max_chars)
    return {
        "schema_version": 1, "research_question": question,
        "all_declared_sources_have_text": complete, "papers": papers, "ideas": ideas,
    }
