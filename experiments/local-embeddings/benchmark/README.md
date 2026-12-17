# Retrieval benchmark

`bench.mjs` compares ways to pick the part of long material a tutor should see for a student's question.

Setup (Node 18+):

    npm init -y && npm i @huggingface/transformers
    # one plain-text file per article, named like the keys in bench.mjs (Wikipedia "extracts" API with explaintext=1)
    node bench.mjs

A question counts as a hit when one of the top 3 chunks (800 characters, 150 overlap) overlaps the section that answers it.
The truncation baseline is a hit when that section lies inside the first 6,000 characters, which is what the student page keeps
of an uploaded file today. Results are in `../FINDINGS.md`.
