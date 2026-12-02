---
status: accepted
---

# The Agent Connector shows a Household's own Kids by name, and Third Parties as readable placeholders

The evening Brief can mask everyone, Kids included (`ai_filter.mask_kids`, ADR 0013), because the program sits between the model and the parent and turns placeholders back into names before the Brief goes out. The Agent Connector has no such step: the parent's own agent answers the parent directly, so nothing of ours can restore a placeholder in its answer, and asking the program to restore one would hand the real name to the model anyway.

So through the Agent Connector the Household's own Kids appear by their everyday names: the parent names them in the question anyway. Third Parties stay masked by default, because the agent's model belongs to an AI company and the point of the AI filter is to send less of other families' data there. Their placeholders say who they are, such as "classmate A", "parent B" or "teacher C", and stay the same within one answer, so an answer like "classmate A has a birthday party on Saturday" still reads. Held-back Messages are left out as in the Brief. A parent can let their agent see Third Parties' names with a switch in `manage`, off by default.

## Considered Options

- **Mask the Kids too, as the Brief does.** Rejected: answers would say "Kid A" with no way back to the name, and the parent's question already contains it.
- **Unmask names only in messages sent to the whole class.** Rejected as the default: it still sends other families' names to the AI company; a parent who wants it can turn the switch on.
- **Mask, then restore in the agent's answer.** Not possible: the answer never passes through the program.

## Consequences

- A Kid's name reaches the agent's AI company through the Agent Connector even when `mask_kids` is on for the Brief.
- The same rules apply when the Agent Connector is later offered from the hosted server.
