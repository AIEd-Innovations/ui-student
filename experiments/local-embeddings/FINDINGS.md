# Findings: should the tutor use local embeddings? (December 17, 2026)

## Short answer
Yes for one specific job, and not yet. The job is letting students ask the tutor about the instructor's **lecture material**, which is
long and which the student side does not receive today. For the lab spec and quiz, which are short, it adds nothing.

## What the tutor sees today
- Lab spec: first 5,000 characters. Quiz answers: about 4,000 characters shared across questions. An uploaded file: first 6,000.
- Generated specs follow a six-section template (Overview, Objectives, Prerequisites, Setup, Tasks, Submission), so they are short
  and fit. Retrieval would not change what the tutor sees.
- Instructor-uploaded lecture material is never sent to students. HANDOFF.md lists this as the "two buckets" item: answer keys stay
  with the instructor, lecture material should be something students can reference. Material like that is long, and this is the case
  where a cutoff loses most of it.

## Test
Stand-in lecture material: five open-licensed Wikipedia articles (linked lists, hash tables, quicksort, recursion, binary search trees),
12,000 to 50,000 characters each. 32 student-style questions, each tied to the section that answers it. Hit = one of the top 3 chunks
(800 characters, so about 2,400 characters sent) comes from that section.

| Method | Hits | Rate |
|---|---|---|
| Keep the first 6,000 characters (today) | 4/32 | 13% |
| Random 3 chunks | 9/32 | 28% |
| Keyword search (BM25) | 12/32 | 38% |
| MiniLM (23 MB) | 21/32 | 66% |
| bge-small (about 33 MB) | 22/32 | 69% |
| Keyword + MiniLM combined | 22/32 | 69% |
| Keyword + bge-small combined | 23/32 | 72% |

Embedding cost in Node with WebAssembly, one machine: MiniLM about 8 ms per chunk, bge-small about 18 ms. A 50,000-character document
is about 80 chunks, so roughly 1 to 2 seconds in total, once, then cached. Browser timings are not measured.

## What to take from it
- Truncation fails on long material (13%, below random chunks because the opening of a document is rarely what a question is about).
  Meaning-based search roughly doubles the keyword baseline and sends less text (2,400 against 6,000 characters).
- Combining keyword and embedding search added little over bge-small alone here. Not worth the extra code unless real questions
  turn out to use exact terms.
- The misses cluster on questions phrased far from the text ("what stops the function from calling itself forever?" for base case,
  "how much extra memory?" for space complexity), which is what a student's wording looks like. Retrieval will miss some questions.

## Limits of this test
- I wrote the questions, so they may fit the method better than real students' questions would. N is 32.
- Wikipedia is a stand-in. Real lecture slides and PDFs are choppier, with figures and code, and extraction from PDFs adds noise.
- It measures whether the right section was retrieved, not whether the tutor's answer got better. That needs the whole pipeline.
- Timings are from Node, not a student's laptop or phone.

## Where it fits
- It fits the hosting: the app is on Vercel serverless, where hosting an embedding model and a vector store is awkward. Browser-side
  retrieval needs neither.
- The privacy argument is weaker than "nothing leaves the device". Lecture material has to be sent to the browser first, and the
  selected pieces still go to the tutor's model as text. The real gains are cost, latency and no extra server.
- Embeddings from a small model cannot be read by a hosted model, so only the retrieval step can be local.

## Recommendation
1. Do not wire this into the tutor yet. First build the two-bucket split and the endpoint that returns lecture material to students,
   because without it there is nothing to retrieve from.
2. Then add retrieval as a small module: split into chunks, embed in a Web Worker, cache vectors in IndexedDB per lab key and
   version, send the top 3 chunks with each question. Start with bge-small; keep keyword search out.
3. Measure with real instructor material and real student questions, and judge answers with and without retrieval.
4. Stop if the real hit rate is under about 50%, or if the model download is a problem on student devices.
