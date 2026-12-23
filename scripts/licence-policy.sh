# The Engine's production licence policy, sourced by scripts/verify.sh and
# scripts/verify-linux.sh. The one copy: a second one drifts, and a gate on a
# different policy reports green for a rule nobody wrote.
#
# The exceptions are pinned to the exact version ADR 0007 ruled on:
# certifi and tqdm are MPL-2.0, allowed as those releases and no other,
# so a future relicense is re-read by a human instead of inherited.
LICENSE_IGNORE="certifi:2026.7.22 tqdm:4.70.0"
# Both classifier and SPDX spellings appear in package metadata, so each
# permissive license is listed in both forms. PSF-2.0 is permissive
# (typing_extensions); composite expressions are allowed only when every
# term is: NumPy's (ADR 0006), packaging's Apache-2.0 OR BSD-2-Clause,
# and regex's Apache-2.0 AND CNRI-Python (ADR 0007). "Apache 2.0
# License" is transformers' spelling of Apache-2.0.
LICENSE_ALLOW="MIT;MIT License;MIT-0;Apache-2.0;Apache 2.0 License;Apache Software License;BSD-2-Clause;BSD-3-Clause;BSD License;3-Clause BSD License;0BSD;ISC;ISC License (ISCL);Zlib;CC0-1.0;BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0;PSF-2.0;Python Software Foundation License;Apache-2.0 OR BSD-2-Clause;Apache-2.0 AND CNRI-Python"
