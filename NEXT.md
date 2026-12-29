# NEXT

```bash
# from the repository root
docker compose up -d --wait postgres && bash scripts/start.sh
bash scripts/test.sh            # full gate; --e2e adds the browser tests
```

Everything possible on this machine is done. What is left needs a decision from the owner:

1. Commit the tree and push it to a private repository, then read the first CI run.
2. Download M5 under its licence, or bring a real data set, and repeat the locked evaluation.
3. Research profile (all models, several seeds): days of CPU time, or a GPU.
4. For a deployment: an identity provider with MFA, TLS, managed keys.
5. Before 2027-01-31: review the accepted LightGBM vulnerability in `infra/trivyignore`.
