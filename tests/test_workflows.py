import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from chemroute.cli import main
from chemroute.discovery import search
from chemroute.literature import index_source, review
from chemroute.routes import canonical, find_precedents, plan, review_tree


MAIN = "The text reports 78 percent yield for substrate A."
SI = "The supporting data specify 78 percent by NMR and 51 percent isolated."


class Reviewer:
    """Deterministic responses let tests isolate evidence and handoff behavior."""

    def __init__(self, unresolved=False):
        self.calls = []
        self.unresolved = unresolved

    def __call__(self, role, _instruction, data):
        self.calls.append((role, data))
        if role in {"paper reader", "independent paper skeptic"}:
            evidence = [{"segment": data["segment"], "quote": data["text"]}]
        else:
            reviews = data["reviews"] if role == "paper adjudicator" else data["papers"][0]["reviews"]
            evidence = [
                item["findings"][0]["evidence"][0] for item in reviews if item["findings"]
            ]
        if role == "paper reader":
            return {"findings": [{"claim": "A yield is reported.", "qualification": "See the source basis.", "evidence": evidence}]}
        if role == "independent paper skeptic":
            return {
                "assessment": "Check whether yield is isolated.",
                "verdicts": [{"finding": 0, "status": "qualified", "reason": "Yield basis matters.", "evidence": evidence}],
                "missed_findings": [],
            }
        if role == "paper adjudicator":
            return {"findings": [{
                "claim": "The text and supplement identify different yield measures.",
                "status": "unresolved" if self.unresolved else "limited",
                "experimental_basis": "NMR and isolated yields are distinct.",
                "limitation": "One substrate establishes no trend.", "evidence": evidence,
            }]}
        if role == "innovation proposer":
            return {"ideas": [{
                "claim": "Improve preparative performance on substrate A.",
                "mechanistic_or_synthetic_rationale": "The reported isolated yield leaves room for improvement.",
                "closest_precedent": "The supplied paper.", "evidence": evidence,
            }]}
        if role == "prior-art adversary":
            return {
                "strongest_prior_art": "The supplied substrate A, with 51 percent isolated yield.",
                "counterargument": "An improvement in NMR yield may fail to survive isolation.",
                "falsifier": "No gain in isolated material under matched workup.",
                "priority_search_query": "substrate A preparative isolated yield", "evidence": evidence,
            }
        if role == "competitive manuscript reviewer":
            return {
                "status": "advance", "reason": "The hypothesis can be tested directly.",
                "defensible_claim": "A hypothesis about isolated yield.",
                "comparison": "Use the reported method at the same scale and workup.",
                "decisive_validation": "Measure matched isolated yields.",
                "limits": "The corpus cannot establish global novelty.", "evidence": evidence,
            }
        raise AssertionError(role)


class LiteratureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "main.txt").write_text(MAIN)
        (self.root / "si.txt").write_text(SI)
        self.manifest = self.root / "manifest.json"

    def prepare(self, status="provided", extra=None):
        papers = [{
            "id": "article-a", "title": "Fixture article", "doi": "10.0000/fixture",
            "main": "main.txt", "supplements": ["si.txt"], "supplement_status": status,
        }]
        if extra:
            papers.append(extra)
        self.manifest.write_text(json.dumps({"research_question": "How strong is the isolated-yield evidence?", "papers": papers}))

    def test_review_reconciles_paper_and_supplement_before_cross_paper_debate(self):
        (self.root / "other.txt").write_text("This separate article provides an independent control.")
        self.prepare(extra={
            "id": "article-b", "title": "Other article", "main": "other.txt",
            "supplements": [], "supplement_status": "none",
        })
        chat = Reviewer()
        report = review(self.manifest, chat)
        self.assertTrue(report["all_declared_sources_have_text"])
        self.assertEqual([data["text"] for role, data in chat.calls if role == "paper reader"],
                         [MAIN, SI, "This separate article provides an independent control."])
        self.assertEqual([role for role, _ in chat.calls[-3:]], [
            "innovation proposer", "prior-art adversary", "competitive manuscript reviewer",
        ])
        paper = report["papers"][0]
        self.assertEqual(paper["sources"][1]["sha256"], hashlib.sha256(SI.encode()).hexdigest())
        self.assertEqual(paper["adjudication"]["findings"][0]["evidence"][1]["segment"], "article-a:1:p1:s1")
        self.assertEqual(report["ideas"][0]["editorial_review"]["status"], "advance")

    def test_missing_supplement_blocks_advancing_an_idea(self):
        self.prepare(status="missing")
        verdict = review(self.manifest, Reviewer())["ideas"][0]["editorial_review"]
        self.assertEqual(verdict["status"], "revise")
        self.assertEqual(verdict["evidence_flags"], ["incomplete_declared_sources"])

    def test_unresolved_cited_segment_blocks_advancing_an_idea(self):
        self.prepare()
        verdict = review(self.manifest, Reviewer(unresolved=True))["ideas"][0]["editorial_review"]
        self.assertEqual(verdict["status"], "revise")
        self.assertEqual(verdict["evidence_flags"], ["unresolved_cited_segment"])

    def test_invented_quote_and_wrong_segment_are_rejected(self):
        self.prepare()
        for change in ({"quote": "The paper reports quantitative isolated yield."}, {"segment": "article-a:1:p1:s1"}):
            with self.subTest(change=change):
                def tampered(role, instruction, data):
                    result = Reviewer()(role, instruction, data)
                    if role == "paper reader":
                        result["findings"][0]["evidence"][0].update(change)
                    return result

                with self.assertRaisesRegex(ValueError, "invalid evidence quote"):
                    review(self.manifest, tampered)

    def test_pdf_page_numbers_and_unreadable_coverage(self):
        pdf = self.root / "paper.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        page = writer.add_blank_page(width=300, height=120)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 15 88 Td ({MAIN}) Tj ET".encode())
        page.replace_contents(stream)
        writer.write(pdf)
        record, segments = index_source(pdf, "fixture:0", "main")
        self.assertEqual(record["pages_without_text"], [1])
        self.assertEqual(segments["fixture:0:p2:s1"]["text"], MAIN)

    def test_cli_sends_separate_role_requests_and_writes_json(self):
        self.prepare()
        reviewer = Reviewer()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                assert self.path == "/v1/chat/completions"
                packet = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert packet["model"] == "fixture-model"
                role_text = packet["messages"][0]["content"]
                role = role_text.split(" in an organic chemistry evidence review.")[0].removeprefix("You are the ")
                result = reviewer(role, "", json.loads(packet["messages"][1]["content"]))
                body = json.dumps({
                    "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(result)}}],
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                out = self.root / "report.json"
                result = main([
                    "review", str(self.manifest), "--model", "fixture-model",
                    "--base-url", f"http://127.0.0.1:{server.server_port}/v1", "--out", str(out),
                ])
                self.assertEqual(result, 0)
                self.assertEqual(json.loads(out.read_text())["model"], "fixture-model")
                self.assertEqual(len(reviewer.calls), 8)
            finally:
                server.shutdown()
                worker.join()


class DiscoveryTests(unittest.TestCase):
    def test_query_and_metadata_only_status(self):
        response = io.BytesIO(json.dumps({"message": {"items": [
            {"DOI": "10.0000/fixture", "title": ["Fixture article"], "issued": {"date-parts": [[2020]]}},
            {"DOI": "10.0000/another"},
        ]}}).encode())
        with patch("chemroute.discovery.urlopen", return_value=response) as get:
            result = search("reaction precedent", 2)
        self.assertIn("query.bibliographic=reaction+precedent&rows=2", get.call_args.args[0].full_url)
        self.assertEqual(result["results"][0]["status"], "metadata_only")
        self.assertEqual(result["results"][0]["year"], 2020)
        self.assertIsNone(result["results"][1]["title"])


@unittest.skipUnless(importlib.util.find_spec("rdkit"), "install the route extra")
class RouteTests(unittest.TestCase):
    def test_engine_contract_curated_precedents_and_stereo(self):
        tree = {
            "type": "mol", "smiles": "C[C@H](O)F", "in_stock": False, "children": [{
                "type": "reaction", "children": [
                    {"type": "mol", "smiles": "O", "in_stock": False},
                    {"type": "mol", "smiles": "CCF", "in_stock": True},
                ],
            }],
        }
        source = {"reference": "fixture", "locator": "page 2"}
        with tempfile.TemporaryDirectory() as dir_name:
            root = Path(dir_name)
            config = root / "config.yml"
            config.write_text("{}")
            exe = root / "fixture-engine"
            exe.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "from pathlib import Path\n"
                f"assert Path.cwd() == Path({dir_name!r})\n"
                f"assert sys.argv[1:3] == ['--smiles', {canonical(tree['smiles'])!r}]\n"
                "assert sys.argv[3:6] == ['--config', str(Path('config.yml').resolve()), '--output']\n"
                f"Path(sys.argv[6]).write_text(json.dumps({[tree]!r}))\n"
            )
            exe.chmod(0o755)
            precedents = root / "precedents.json"
            precedents.write_text(json.dumps({"precedents": [
                {"id": "exact", "product": "C[C@H](O)F", "reactants": ["CCF", "[OH2:1]"], "source": source},
                {"id": "other-precursors", "product": "C[C@H](O)F", "reactants": ["CCCl", "O"], "source": source},
                {"id": "other-isomer", "product": "C[C@@H](O)F", "reactants": ["CCF", "O"], "source": source},
            ]}))
            report = plan(tree["smiles"], config, precedents, str(exe))
            lookup = find_precedents(tree["smiles"], [], precedents)
            self.assertEqual([item["relationship"] for item in lookup["matches"]], ["product_match"] * 2)
        route = report["routes"][0]
        step = route["steps"][0]
        self.assertEqual(route["status"], "candidate_route")
        self.assertFalse(route["all_precursors_in_configured_stock"])
        self.assertEqual(step["status"], "model_prediction")
        self.assertEqual(step["reactant_nodes"], ["1.1", "1.2"])
        self.assertEqual(step["reactants"], ["O", "CCF"])
        self.assertEqual([(p["id"], p["relationship"]) for p in step["curated_precedents"]],
                         [("exact", "exact_structure"), ("other-precursors", "same_product_only")])
        with self.assertRaisesRegex(ValueError, "tree root differs"):
            review_tree(tree, canonical("C[C@@H](O)F"), {})
