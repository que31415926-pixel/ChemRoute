"""AiZynthFinder route adapter and structure-level precedent checks."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from .literature import field


def canonical(smiles):
    from rdkit import Chem

    if not isinstance(smiles, str) or not smiles.strip() or any(c.isspace() for c in smiles):
        raise ValueError("expected a non-empty SMILES without annotations or whitespace")
    molecule = Chem.MolFromSmiles(smiles)
    if molecule is None:
        raise ValueError(f"invalid SMILES: {smiles!r}")
    for atom in molecule.GetAtoms():
        atom.SetAtomMapNum(0)
    return Chem.MolToSmiles(molecule, isomericSmiles=True)


def precedent_index(path):
    index, ids = {}, set()
    if path is None:
        return index
    records = json.loads(path.read_text(encoding="utf-8"))
    for item in field(records, "precedents", list):
        identity = field(item, "id")
        if identity in ids:
            raise ValueError(f"duplicate precedent id: {identity}")
        ids.add(identity)
        product = canonical(field(item, "product"))
        reactants = tuple(sorted(canonical(smiles) for smiles in field(item, "reactants", list)))
        if not reactants:
            raise ValueError(f"precedent {identity} must have reactants")
        source = field(item, "source", dict)
        reference = {
            "id": identity, "product": product, "reactants": list(reactants),
            "source": {key: field(source, key) for key in ("reference", "locator")},
        }
        index.setdefault(product, []).append((reactants, reference))
    return index


def match_precedents(index, product, reactants):
    matches = []
    for key, reference in index.get(product, []):
        if reactants is None:
            relationship = "product_match"
        elif key == reactants:
            relationship = "exact_structure"
        else:
            relationship = "same_product_only"
        matches.append({"relationship": relationship, **reference})
    return sorted(matches, key=lambda item: item["relationship"])


def find_precedents(product, reactants, path):
    product = canonical(product)
    reactant_key = tuple(sorted(canonical(smiles) for smiles in reactants)) if reactants else None
    return {
        "schema_version": 1, "product": product,
        "reactants": list(reactant_key) if reactant_key else [],
        "matches": match_precedents(precedent_index(path), product, reactant_key),
    }


def review_tree(tree, target, index):
    steps, precursors = [], []

    def visit(node, node_id):
        if field(node, "type") != "mol":
            raise ValueError("expected molecule node")
        product = canonical(field(node, "smiles"))
        children = node.get("children", [])
        if not isinstance(children, list) or len(children) > 1:
            raise ValueError("expected at most one reaction per molecule in a route tree")
        if not children:
            precursors.append({
                "node_id": node_id, "smiles": product,
                "in_configured_stock": field(node, "in_stock", bool),
            })
            return
        reaction = children[0]
        if field(reaction, "type") != "reaction":
            raise ValueError("expected reaction node")
        reactant_nodes = field(reaction, "children", list)
        reactants = [canonical(field(child, "smiles")) for child in reactant_nodes]
        if not reactants:
            raise ValueError("route reaction has no reactants")
        reactant_key = tuple(sorted(reactants))
        precedents = match_precedents(index, product, reactant_key)
        child_ids = [f"{node_id}.{number}" for number in range(1, len(reactant_nodes) + 1)]
        steps.append({
            "step": len(steps) + 1, "product_node": node_id, "reactant_nodes": child_ids,
            "product": product, "reactants": reactants,
            "status": "model_prediction", "curated_precedents": precedents,
        })
        for child, child_id in zip(reactant_nodes, child_ids):
            visit(child, child_id)

    if target != canonical(field(tree, "smiles")):
        raise ValueError("route tree root differs from the requested target")
    visit(tree, "1")
    all_in_stock = all(item["in_configured_stock"] for item in precursors)
    status = "candidate_route"
    if not steps:
        status = "target_in_stock" if all_in_stock else "no_disconnection_found"
    return {
        "status": status, "steps": steps, "precursors": precursors,
        "all_precursors_in_configured_stock": all_in_stock,
    }


def plan(target, config, precedents=None, executable="aizynthcli", timeout=900):
    target = canonical(target)
    index = precedent_index(precedents)
    config = config.resolve(strict=True)
    config_digest = hashlib.sha256(config.read_bytes()).hexdigest()
    if (config.parent / target).exists() or Path(target).is_absolute():
        raise ValueError("target would be interpreted by aizynthcli as a file path")
    # Resolve the executable before changing directories to preserve relative CLI paths.
    exe = shutil.which(executable)
    if exe is None:
        raise ValueError("aizynthcli not found; install AiZynthFinder or pass --aizynthcli")
    with TemporaryDirectory() as scratch:
        trees = Path(scratch) / "trees.json"
        try:
            subprocess.run(
                [str(Path(exe).resolve()), "--smiles", target,
                 "--config", str(config), "--output", str(trees)],
                cwd=config.parent, capture_output=True, text=True, check=True, timeout=timeout,
            )
        except subprocess.CalledProcessError as error:
            detail = (error.stderr or error.stdout).strip()[-1200:]
            raise ValueError(f"AiZynthFinder exited with code {error.returncode}: {detail}") from error
        if not trees.is_file():
            raise ValueError("AiZynthFinder did not produce its route JSON")
        raw = json.loads(trees.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("AiZynthFinder route JSON must be a list of trees")
    return {
        "schema_version": 1, "engine": "AiZynthFinder", "target": target,
        "engine_config_sha256": config_digest,
        "routes": [review_tree(tree, target, index) for tree in raw],
    }
