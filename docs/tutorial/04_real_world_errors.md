# Step 4: Handling Errors in Real-World Data

Production crawls face malformed card fields (`"N/A"` prices) and transient HTTP errors (`503 Service Unavailable`) on linked detail pages. Without explicit error policies, a single bad record aborts the whole page.

In this step, we test against a corrupted snapshot (`category_corrupted.html`):
- Card 1 (`A Light in the Attic`) is valid and links to an available detail page.
- Card 2 (`Broken Price Book`) has price `"N/A"`. `.map(..., on_error="skip")` quarantines this card cleanly and continues with Card 3.
- Card 3 (`Unavailable Detail Book`) links to `book_missing.html`, raising `RuntimeError("HTTP 503 ...")`. `follow(..., on_error="null")` keeps the card itself (`details: None`) while recording the failure path and message in `det.errors`.

## Schema & Output (`backend="lite"`)

```python
--8<-- "examples/books_to_scrape/step4_errors.py"
```

```text
--8<-- "examples/books_to_scrape/step4_errors.out"
```

**Next:** [Step 5 — Complete Parser](05_complete_parser.md).
