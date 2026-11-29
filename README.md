# ChemRoute

ChemRoute is an early-stage project for evidence-backed organic synthesis planning.

## Scope

- **Reaction precedent search** surfaces reported transformations from literature, supporting information, patents, and reaction datasets. Each result links to its source and exact location when available.
- **Retrosynthesis and route review** generates candidate routes, links evidence to each step, and flags unresolved questions about stereochemistry, starting-material availability, and feasibility.

## First milestone

Given a target structure, produce a machine-readable set of candidate routes, with source references and a review status for each proposed step. Record direct precedents, analogous precedents, and model predictions as distinct evidence types.

Reviewed steps can be passed to [ChemFlow](https://github.com/que31415926-pixel/Chem_workflow) when a research question warrants a computational study.

## Status

Repository initialized. The search and planning workflows are planned.
