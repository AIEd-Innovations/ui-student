# Local embeddings prototype

Not wired into the student app. Open `index.html` through any static server (for example `python3 -m http.server`
from this folder). It runs a small embedding model (all-MiniLM-L6-v2, via transformers.js) in the browser tab, indexes
pasted lab text and finds the pieces closest in meaning to a question.

Why: Professor Kalathas suggested that models running in the student's browser could take over some work (semantic
search over lab material) and could turn text into embeddings locally, so less raw text has to go to a larger model.

What this proves: search by meaning works with no server and no API key, and the lab text stays in the page.
What it does not prove: sending embeddings to a larger model. Embeddings from different models are not
interchangeable, so a hosted model cannot read this model's vectors. The realistic use is retrieval: pick the few
relevant pieces locally, then send only those pieces (as text) to the tutor, which also shortens the prompt.
Open questions: model download size on student devices, accuracy on code-heavy labs, and a worked comparison with the
tutor's current "first 5,000 characters" truncation.

## First result (Dec 16, 2026, one browser, four-paragraph sample lab)
The model loaded and indexed in a few seconds. Two of three questions found the right paragraph ("how do I check my wiring
before turning it on?" and "explain the loop voltage rule", similarity 0.31 and 0.57). "What deliverable do I submit?" ranked the
grading paragraph first instead of the submission paragraph (0.14). So it helps, but short questions with different wording than
the text are weak, and a real test needs real labs.
