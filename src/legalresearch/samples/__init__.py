"""Synthetic sample data for LexResearch AI.

``dataset`` holds the content (product-spec §11, written by hand, no provider output and no
retrieved text in it) and ``seed`` writes it into the configured database through the normal
service layer:

    PYTHONPATH=src python -m legalresearch.samples.seed --db data/sample.sqlite3

Nothing here is legal authority and none of it is verified. See
:data:`legalresearch.samples.dataset.SAMPLE_WARNING`.
"""
