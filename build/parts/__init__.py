"""Build parts, one module per pipeline stage.

Each module exposes `main()`. Parts not yet ported to Python fall back to their
legacy shell script via build.orchestrator (incremental migration bridge).
"""
