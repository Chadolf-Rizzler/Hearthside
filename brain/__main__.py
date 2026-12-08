"""`python -m brain`: her brain (Flask-SocketIO). The module is imported by its own name, so the parts that read
its live state (`from brain import state as live`) see the one copy."""
from brain.server import main

main()
