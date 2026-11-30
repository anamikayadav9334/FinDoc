"""All AI calls go through this package. No other code calls a model directly.

LiteLLM is told to use its bundled model price list instead of fetching one from the
internet when it loads, and its telemetry is turned off.
"""

import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("LITELLM_TELEMETRY", "False")
