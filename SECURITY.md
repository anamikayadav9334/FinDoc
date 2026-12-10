# Security policy

Please report vulnerabilities privately through GitHub's **Report a vulnerability** (Security tab → Advisories). Do not open a public issue, and never attach real bills: reproduce with the synthetic samples.

We aim to acknowledge reports within 7 days.

## Using FinDoc over your network

FinDoc listens on 127.0.0.1 only. If you set `FINDOC_BIND` to open it to your network (this needs `FINDOC_AUTH=on`), set your PIN **before** changing `FINDOC_BIND`. Until a PIN exists, anyone on the same network who opens FinDoc first can set one.
