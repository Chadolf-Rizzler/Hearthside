"""Her document knowledge base: local reference documents (notes, Markdown, PDFs, HTML, code) indexed with
the same local bge-m3 embedder as her memory, kept apart from it under data/knowledge/.

Nothing here talks to a model provider or to Flask: knowledge/service.py runs the indexer, knowledge/retrieve.py
ranks chunks and renders the reference block, and brain/knowledge.py is the brain-side wiring (routes, the
per-turn retrieval and the prompt hook).
"""
