# ChemRoute

ChemRoute helps organic synthesis researchers connect candidate routes and research ideas to evidence. It is a standalone Python CLI with versioned JSON output for use by Chemaster. Reaction and mechanism questions that need quantum chemistry can go to [ChemFlow](https://github.com/que31415926-pixel/Chem_workflow).

| Command | Input | Output |
| --- | --- | --- |
| `search` | A reaction or research question as a bibliographic query | Crossref candidates with DOI, title and year |
| `precedents` | Product and optional reactant SMILES, curated records | Matching reported structures with source locators |
| `review` | A research question, full-text articles and supporting information | Source coverage, per-paper judgments, disputed evidence and research candidates with review verdicts |
| `route` | A target SMILES, AiZynthFinder settings and optional curated precedents | Retrosynthetic trees with stock checks and step-level structure matches |

## Install

Use Python 3.10 or later for ChemRoute.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[route]'
```

Install with `-e .` if you only need search and review.

## Discover and review papers

```sh
chemroute search "nickel-catalyzed cross-electrophile coupling asymmetric scope" --limit 10
chemroute review manifest.json --model YOUR_SERVER_MODEL_ID --out review.json
```

By default, `review` sends the supplied documents to a local OpenAI-compatible server at `http://127.0.0.1:8080/v1`. Set `--base-url` or `CHEMROUTE_BASE_URL` to change it, `CHEMROUTE_API_KEY` when authentication is required, and `--model` or `CHEMROUTE_MODEL` to the ID advertised by the server. The server must support JSON-object responses. For a remote endpoint, the supplied text is transmitted to that endpoint.

A search result has status `metadata_only`. To review a paper, obtain its complete text and available supplements and reference them in a manifest. Paths are relative to the manifest directory. PDF, UTF-8 text and Markdown are supported.

```json
{
  "research_question": "Which substrate classes have convincing isolated-yield and stereoselectivity evidence?",
  "papers": [
    {
      "id": "study-a",
      "title": "Title of the article",
      "main": "papers/study-a.pdf",
      "supplements": ["papers/study-a-si.pdf"],
      "supplement_status": "provided"
    }
  ]
}
```

Add a `doi` for convenient source lookup. Set `supplement_status` to `none` when an article has no supporting information, or `missing` when any required supplement is unavailable. The latter can still list the supplements you have.

- **Paper reader and skeptic.** Separate requests inspect each readable segment. The skeptic must give every finding an explicit verdict and can add overlooked results. ChemRoute checks every quoted excerpt against the cited segment after whitespace normalization.
- **Paper adjudicator.** Reviews the evidence and disagreements for one paper. It reconciles primary text and supplements, records experimental support and limits, and flags discrepancies that remain unresolved.
- **Research council.** The proposer identifies a concrete advance over the closest supplied work. A prior-art adversary challenges each idea, specifies a falsifier, and supplies a follow-up search query. A manuscript reviewer sets the strongest fair comparison, decisive validation and defensible claim. `advance` means the candidate merits validation within the supplied corpus. Incomplete declared sources and cited unresolved segments block that verdict.

Reports include source hashes, physical PDF page numbers, stable segment IDs, original quotations, and model judgments. The evidence checks verify quotation identity and location. Assessing scientific interpretation still requires checking the underlying data. PDF extraction reads text layers. It can miss structures, figures, scanned pages and table layout. Review all such material separately or supply a checked transcription. Pages with no extracted text are listed explicitly. If verified excerpts exceed the model's working budget, reduce the corpus or set `--council-chars` to a suitable value. Evidence is never silently dropped to fit that budget.

## Generate and review a route

The route adapter uses [AiZynthFinder](https://molecularai.github.io/aizynthfinder/) for search and [RDKit](https://www.rdkit.org/) for structure matching. AiZynthFinder 4.4.1 has a different RDKit requirement, so give it a separate Python 3.12 virtual environment. The upstream [public-data command](https://molecularai.github.io/aizynthfinder/) downloads the USPTO policy and ZINC stock.

```sh
python3.12 -m venv .venv-aizynth
.venv-aizynth/bin/pip install 'aizynthfinder==4.4.1' 'pyarrow>=16,<20'
mkdir -p aizynth-data
.venv-aizynth/bin/download_public_data aizynth-data
chemroute route 'CCOC(C)=O' --config aizynth-data/config.yml \
  --aizynthcli .venv-aizynth/bin/aizynthcli --out routes.json
```

Supply `--precedents precedents.json` to attach records from your own curated reaction sources. For each entry provide an `id`, `product` SMILES, a `reactants` list, and `source` with a DOI or other `reference` and a `locator` such as a page, figure, or specific example. The top-level object contains a `precedents` array. ChemRoute preserves stereochemistry when matching, requires the entire reactant set for `exact_structure`, and records `same_product_only` when the target matches but precursors differ. Match status describes structure identity. Yield, selectivity, conditions, feasibility and actual availability still require review. Engine stock status refers to the configured stock.

Use the same dataset for structure lookup without running the route engine.

```sh
chemroute precedents 'CCOC(C)=O' --reactant 'CCO' --reactant 'CC(=O)O' --data precedents.json
```

Each output route keeps the engine order and identifies the branches using product and reactant node IDs. Candidate steps carry `model_prediction` status with any matching curated records attached. Reports can be sent to standard output by omitting `--out`.

## Tests

```sh
python -m unittest discover -s tests -v
```

The suite exercises the model protocol over local HTTP, evidence coverage, citation and disagreement handling, metadata search, and the route adapter. It uses small deterministic inputs and requires neither a GPU nor network access.
