"""Master AI: a paper-only multi-agent fund on the Tangirala Terminal's live data.

Nothing in this package can reach a broker. It imports nothing from ``nexus.dhan`` (a test enforces it); prices come
from the live board, the option desk and cached daily history; every order is simulated and charged like a Dhan
contract note. Real execution is Stage 5 and is not authorized.
"""
