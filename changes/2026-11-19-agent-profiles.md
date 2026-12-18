New `ASK_AI["AGENT_PROFILES"]` setting and `agent_profile` argument
(`ask()`, `Pipeline.run`, the MCP surfaces and `manage.py ask_mcp
--agent-profile`). A profile narrows an agent below the user it acts for: it
sees only the profile's models (intersected with the user's scope and view
permissions, superusers included) and loses the profile's excluded fields. A
profile can never widen access. Narrowed calls are audited as
`scope="<scope>+agent:<profile>"`, which also keeps the wider scope's cached
answers away from the agent. Unknown profiles fail closed and profiles are
validated at startup.
