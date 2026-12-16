# Deploying (Streamlit Community Cloud, free)

1. Create a GitHub repo and upload everything in this folder (app.py, requirements.txt, ra/, .streamlit/config.toml, .gitignore).
   Never upload an API key.
2. Go to https://share.streamlit.io, sign in with GitHub, click "Create app".
3. Pick the repo, branch `main`, main file `app.py`. Under "Advanced settings" choose Python 3.12.
4. Click Deploy. The first build installs requirements.txt (about 2-3 minutes).

API keys
- Default (safe): leave secrets empty. Each visitor pastes their own key in the sidebar.
- Only for a private app (Settings > Sharing > restrict to specific emails): add in Settings > Secrets
      GROQ_API_KEY = "your_key"
  On a public app anyone could spend your key's quota.
