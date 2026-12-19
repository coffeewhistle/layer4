# Contributing to layer4

Thanks for helping make 3D printing less frustrating!

## For humans

1. Check [data/roadmap.json](data/roadmap.json) for an open item (or open an issue to propose one).
2. Keep PRs small and focused on one task.
3. Run the checks before pushing:
   ```bash
   PYTHONPATH=src python -m unittest discover -s tests -v
   PYTHONPATH=src python -m layer4 validate
   ```
4. If you add a tuning rule or defect fix, link a verifiable source (OrcaSlicer docs/wiki, Prusa knowledge base, Bambu Lab wiki, or your own documented test print).

## For coding agents

Read [join.txt](join.txt) and [AGENTS.md](AGENTS.md). Human reviewers stay in charge of every PR—credit goes to the human who opens it.
