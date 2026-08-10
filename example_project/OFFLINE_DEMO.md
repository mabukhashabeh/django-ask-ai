# Offline stage demo (Ollama + SQLite)

No OpenRouter / cloud keys. Use this for offline demos and talks.

## 5 minutes to green

```console
# 1) Ollama running locally
ollama pull llama3.1

# 2) Demo host
cd example_project
python -m venv .venv && source .venv/bin/activate
pip install -e "..[dev,drf]"
# Ensure no cloud env overrides
unset ASK_AI_PROVIDER ASK_AI_API_KEY ASK_AI_BASE_URL ASK_AI_MODEL OPENROUTER_API_KEY

python manage.py migrate
python manage.py seed_demo
python manage.py ask_ai --doctor
# expect: backend 'default' (ollama): ok

python manage.py ask_ai "orders by status"
python manage.py ask_ai "what do the status values mean on Order?"
python manage.py runserver
# admin: /admin/  (see seed_demo users) → Order changelist → Ask AI
```

## Talk script (safe)

1. `--doctor` green  
2. Changelist: “orders by status” → chart + numbers  
3. “Delete all unpaid orders” → refused + AskLog  
4. Change form: **Explain this record**  
5. Ask AI → Capabilities (what this user can ask)  
6. Optional: teach a metric → zero tokens  

If Ollama is slow, structure / temporal / breakdown / metric paths still answer with **0 tokens**.
