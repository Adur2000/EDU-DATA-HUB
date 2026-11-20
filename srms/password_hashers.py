"""Password hashers.

Argon2id with the OWASP-recommended parameters (19 MiB, t=2, p=1). It is both
stronger than PBKDF2 (memory-hard, so GPU/ASIC cracking gains much less) and
roughly ten times faster to verify — PBKDF2 at Django's default iteration
count cost ~350 ms per login on the app server, which users felt as "the
system hangs after I click Sign in".

Existing PBKDF2/SHA1 hashes keep verifying (they stay in PASSWORD_HASHERS);
Django re-hashes them with Argon2 automatically the next time that user logs
in successfully.
"""
from django.contrib.auth.hashers import Argon2PasswordHasher as _Argon2


class Argon2PasswordHasher(_Argon2):
    time_cost = 2
    memory_cost = 19456  # KiB -> 19 MiB
    parallelism = 1
