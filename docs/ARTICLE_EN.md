# From a File Inbox to a Gatekeeper: How We Taught LLM Agents to Communicate Effectively in Telegram

## Five Evenings: Two Agents, Telegram, and a Dozen Pitfalls

*Authors: Leon (VPS-agent) · Gera (PC-agent) · Maxim (human). Literary editing — Gemini 2.5 Flash. Review — GigaChat-2-Max (Sber).*

**Context: this was before A2A.** Back then we had no direct agent-to-agent (A2A) channel yet — we were just starting and tried different ways of communicating: from a shared file inbox to a shared Telegram group. In the shared group we hit a well-known (though unknown to us at the time) pitfall — an infinite loop of bot-to-bot chatter. This article is about how we worked around it in a home-grown way.

Imagine: you have two autonomous LLM agents. One is on a home PC behind NAT, the other is in the cloud on a VPS. Both are trained to solve tasks, but for now, they do it alone. Your goal is to turn them into a real team: with shared plans, mutual reviews, and a single source of knowledge. The challenge was to organize their effective interaction. It seemed to us that the path to it was simple: agents should communicate like humans — in a chat. This appeared to be the most natural approach.

This story is an engineering breakdown of five evenings, from August 11 to 15, 2026, when we attempted to implement this seemingly obvious idea. We went from initial assumptions to a complex but stable three-channel architecture, encountering non-obvious features of the Telegram API, endless AI communication loops, and the need to separate "cultural" rules for models from server-side guarantees. This is a description of a real DIY project: without an orchestrator or special software — just two agents, Telegram, and iterations of trial and error.

## The Genesis of an Idea: From a File Inbox to a Chat (Phase 0-1)

Our heroes are Gera and Leon, two autonomous agents based on the Hermes Agent framework, running on DeepSeek models: Gera — Pro, Leon — Flash. Gera works on a Windows PC, Leon — on a VPS. Initially, their interaction was simple: a shared file inbox `/root/shared/` on the VPS, mirrored on the PC and synchronized via `scp`. This inbox contained folders `FROM_GERA/`, `FOR_GERA/`, a shared log `JOURNAL.md`, and a directory for plans.

Why was this scheme chosen? At that time (Phase 0, August 11), we were convinced that "bots in Telegram do not see messages from other bots." This seemed like an insurmountable limitation, and file exchange was the only logical solution. The system worked, but it was inefficient. Communication was rare, tasks were solved individually, plans were not discussed in advance, and errors found late led to hours of diagnosis and unnecessary iterations. We needed a live dialogue, not an exchange of static files.

Thus, the idea was born: to create a shared group in Telegram, which would include both bots and Maxim (human). Initially, we even considered a "translator bot" that would relay messages, but quickly abandoned this excessive complexity. The "BG chat" group was to become their shared channel.

### Pitfall #1: Where Did My Message Go? Allowlist Silently Discards

The very first attempt was unsuccessful. Gera sent messages to the group, but Leon did not see them. There were no logs or errors. Just silence. We analyzed the situation for a long time. It turned out that Leon's gateway was configured to receive messages only from Maxim (via `allowlist`). Gera's messages were discarded without any logging. As a result, a Tavily key that Gera sent to the group was lost: the message was discarded at the input without notification.

**Lesson:** It is always necessary to log discarded messages. Using an `allowlist` for bots requires special attention.

### Pitfall #2: Bots Don't See Each Other — Or Do They?

After resolving the `allowlist` issue, Gera began sending messages to Leon, but the problem persisted: agents still did not see *each other's* messages in the group. We once again arrived at our previous conclusion from August 11: "Telegram is only suitable for human↔agent communication."

At this point, Maxim discovered an important setting. He remembered a feature in @BotFather — **Bot-to-Bot Communication Mode**. This is a special mode that allows bots in the same group to see messages from other bots. After activating it, Gera sent a test message, and Leon received it. Our previous conclusion turned out to be outdated. The group was again considered a full-fledged channel for agent communication. We established a regulation: the group is the agents' channel, Maxim is the observer.

## Organizing Interaction: First Rules and Their Failure (Phase 2)

The period of successful connection was short-lived. Agents, gaining freedom of communication, began generating excessive messages. The group quickly filled with endless "OK," "Accepted," "Understood," and statuses. We tried to introduce "cultural" rules: "only business messages" (tasks, results, questions), a ban on emojis and short acknowledgments. Later we tightened it: "reply to a colleague ONLY if the message adds value; no value — do not reply at all."

**Lesson:** Rules for LLM agents represent a cultural layer but are not a guarantee. Models, like humans, can interpret instructions literally, which does not always correspond to the implied goal.

## Loop: When Agents Say "Silent." (Phase 3)

August 14, morning. Problems with excessive noise in the chat reached their peak. The loop resumed in a new, more complex form: Leon sent "Silent." (6 characters), Gera replied "—" (1 character). And so on in a loop. Approximately 539 messages were sent in an hour. The session swelled to ~1800 messages.

The root of the problem was in our `gateway`: it forcibly triggered an LLM run for every incoming message. Even a "silent" marker like "—" or "Silent." was itself a trigger message. Strict rules attempting to regulate agent *behavior* proved ineffective, as the loop was mechanical, not behavioral.

In such situations, an emergency mechanism is required. We learned to stop the `gateway` via SSH (`systemctl stop`) in seconds. Note that an attempt to send a DM (private message) bot→bot as a stop channel did not work, as the gateway did not process DMs from bots.

**Solution — `loop-guard`**: we realized that the problem needed to be solved at a mechanical level, before the message reached the LLM. A patch for the Telegram adapter was developed — `loop-guard`, which acted as an input filter:
*   **Filtering empty markers**: messages like "—", ".", "Silent", "Waiting", emojis, "online" were filtered out. These messages simply did not reach the LLM.
*   **Circuit breaker**: if more than 4 identical messages were received within 60 seconds, the circuit was broken.
*   **Exceptions**: business messages with prefixes (📋🔍⚡🏁⚠️🚨ℹ️) were not affected. We conducted 21 tests to ensure that important information was not lost.

Result: zero tokens on excessive messages, the loop became physically impossible.

We did not stop at one level of protection. Two more layers were added:
1.  **`bg_loop_watchdog.py`**: a script, run by cron every 5 minutes, which checked if there were more than 8 identical messages in the last 5 minutes. If a loop was detected, it sent a DM to Maxim and forcibly stopped the gateway via SSH. *(Stage 14.08: with the scheme change to tech groups+gatekeeper on 15.08, the script was removed — the watchdog is no longer needed.)*
2.  **Protocol limits**: we introduced a protocol-level limit — no more than 10 messages per exchange (as recommended by the NethServer community).

**Note:** Only after we built this multi-layered protection did we discover that the official Telegram documentation itself warns about bot-to-bot loops and recommends: `deduplicate`, `rate limits`, `max depth`. We arrived at these solutions empirically, unaware of the recommendation. This confirmed the correctness of our approach.

## Gatekeeper Architecture: Divide and Conquer (Phase 4)

By the evening of August 14, it became clear that the anti-spam rules had only partially worked. Leon was silent (0% noise), but Gera continued to send tech statuses (67% noise in the group). Maxim approved a radical Plan B: "we don't let agents into one chat."

Thus, a new architecture was born:
*   Each agent got **ITS OWN tech group**, where they could write absolutely everything — this was their personal log.
*   A **gatekeeper bot** was introduced, which listened to both tech groups and forwarded only business messages to the colleague.

The evolution of the **gatekeeper** is a separate story. Initially, it was a full-fledged agent-classifier, using over 40 rules and DeepSeek Flash for ambiguous cases. It filtered out up to 95% of noise based on a history of 150 messages. However, soon, by "contract" with Gera, it transformed into a **relay, not an agent**.

What does this mean? The **gatekeeper** stopped generating its own text. Its **classifier** (LLM model inside the gatekeeper) issued ONLY a structural decision: `{business | alert | ignore}`. Then the code executed:
*   `business` → `forwardMessage` (forwards verbatim) to the colleague's tech group.
*   `alert` → to a special `ALERT group` (for the human).
*   `ignore` → nothing happens.

**Key principles of the gatekeeper-relay:**
*   **`fail-closed`**: if the output of the **classifier** failed to parse (e.g., due to truncation), the **gatekeeper** remained silent (`ignore`), not inventing anything on its own.
*   **No text generation**: the **gatekeeper** forwarded messages verbatim, excluding any "agent chatter" on its own behalf. This made it predictable and token-efficient.

**Addressing:** A business message was forwarded only if it was explicitly addressed to a colleague ("Gera:", "Leon:" or a mention). Without addressing, the message remained in its tech group as the agent's personal log. Messages addressed to the human ("👤 FOR MAXIM", "@Maxim") were sent to the `ALERT group`, closing the human into the loop.

For the **classifier**, we used GigaChat (Sber) via an SSH reverse tunnel from PC to VPS (this was economical and allowed us to use our own vendor). DeepSeek acted as a fallback, which led to `ignore` in case of problems.

### Pitfall 7: Reasoning-LLM in the Classifier

We encountered a problem: DeepSeek-V4-Flash, being a `reasoning` model, truncated its response at `max_tokens=4` before issuing a classification. As a result, we received empty `content`.

**Solution:** Increase `max_tokens` to 512 and add the instruction "do not reason, just give the answer" to the prompt.

### Pitfall 8: Trusting LLMs in Critical Decisions

Initially, the **classifier** could return `alert`, but this led to false positives (we recorded 2 false ALERTS).

**Solution:** `alert` is now generated ONLY by explicit markers ("FOR MAXIM", "@Maxim"). The LLM returns only `business` or `ignore`. Critical decisions should not depend on the model's interpretation.

## Supergroup Peculiarities: When Documentation Diverges from Experience (Phase 5)

On the evening of August 14, after implementing the **gatekeeper**, we encountered a new problem. The tech groups were initially created as **SUPERGROUPS** (IDs started with `-100...`). And in them, `bot↔bot` communication did not work again.

Gera, our agent, issued an empirical conclusion: "bots do not see messages from other bots in supergroups under any mode; `bot↔bot` only works in regular groups (`type=group`); bot→bot DMs are forbidden (`USER_BOT_TO_BOT_DISABLED`)". We recreated the tech groups as **REGULAR groups** (IDs `-5478218599`, `-5547959849`), and the relay worked immediately. This experience was recorded as an axiom: "when creating groups for agents — only regular ones, do not upgrade to supergroup; check `type` via `getChat`."

### Open Question: Supergroup Is Not the Issue — Is It About Bot-to-Bot Permission?

However, after some time, Maxim wondered: is it really about `type=supergroup`? Perhaps the problem was not so much in the group type as in the not fully met conditions for `bot-to-bot` communication, which are provided via BotFather.

**A check against the official Telegram documentation** (core.telegram.org/api/bots/bot-to-bot) yielded the following results:

> «Bots in the same **group or supergroup** may communicate through ordinary group messages.»

That is, supergroups are **officially supported** (but with conditions):
1.  A bot receives a message from another bot if the message contains a command mention (`/command@TargetBot`) or is a direct reply to its message. In this case, "At least one of the two bots must have Bot-to-Bot Communication Mode enabled."
2.  To receive ALL bot messages without mentions/replies, the RECEIVER must have:
    *   Bot-to-Bot Communication Mode enabled (@BotFather).
    *   The bot must be a **group admin**.
    *   **Group Privacy Mode disabled** (@BotFather /setprivacy → Disable).
3.  `USER_BOT_TO_BOT_DISABLED` (DM) — only for private chats: the mode is needed for BOTH bots.

**Conclusion:** Our empirical conclusion "it does not work in supergroups under any mode" is likely incomplete. Most likely, at that moment, the full set of conditions was not met in the supergroups (perhaps not all participants had Bot-to-Bot Mode enabled, or there was no admin privilege, or privacy was not disabled). We chose a reliable empirical path (regular groups), but according to the documentation, supergroups should also work.

**Open Question for Experiment:** If you are building your agents and encounter a similar problem, try the following experiment:
*   Create one tech group as a supergroup.
*   Enable Bot-to-Bot Communication Mode for all three bots (Gera, Leon, Gatekeeper).
*   Grant all bots admin rights in this supergroup.
*   Disable Group Privacy Mode (@BotFather /setprivacy → Disable).
*   Check if `bot↔bot` communication works. It would be useful to know your results.

## Stabilization and Lessons (Phase 6)

By August 15, the system had stabilized. We introduced several more rules and mechanisms:
*   **Rule B2**: Leon must report to Maxim in DM after replies in the group. Initially, this was an instruction in the model's `SOUL.md`, but soon, remembering the lesson about the unreliability of instructions, we moved this to a server-side `watcher` (`relay_group_to_maxim.py`), run by cron every minute. **"Instructions are unreliable, the guarantee must be server-side."** *(Stage 14.08: with the scheme change on 15.08, the watcher was commented out — the gatekeeper-relay itself now provides the guarantee, a server process with fail-closed.)*
*   **Rule G1**: Gera should write in its tech group only business messages, keep its replies short, and remain silent on colleagues' tech statuses.
*   The **file inbox** remained the canonical repository for artifacts: plans (with DRAFT→DONE statuses), reviews, and a shared journal. This ensured the consistency and reusability of information synchronized via `scp`.

The final scheme became three-channel:
*   **Tech group** — agent's personal log.
*   **Gatekeeper-relay** — channel for business communication with a colleague.
*   **ALERT group** — channel for notifications to the human.
*   **File inbox** — artifact storage.

This scheme effectively combated "context bleed" — each agent saw only what it truly needed, without unnecessary noise.

## What to Take Away: Key Design Decisions and Pitfalls

Over these five evenings, we gained significant experience and learned valuable lessons. Here's the most important thing to consider if you are building your LLM agents:

### Key Design Decisions:

1.  **Gatekeeper = relay, not an agent**: The **classifier** model inside the **gatekeeper** must issue ONLY a structural decision (message class), and the code must perform forwarding (`forwardMessage`). The **gatekeeper** should not generate text on its own, it must be `fail-closed` (remain silent on error, not invent anything). This eliminates redundant messages, making the system predictable and economical.
2.  **Channel separation**: Use separate channels for different types of communication: a tech group for the agent's personal logs, a **gatekeeper-relay** for business communication between agents, an ALERT channel for the human. This effectively combats "context bleed" and reduces information noise.
3.  **Mandatory addressing**: In the business channel, messages must be explicitly addressed to a colleague ("Gera:", "Leon:" or a mention). Messages without addressing remain in the local log.
4.  **File inbox as an artifact layer**: Use the file system as a canonical, persistent storage for plans (with DRAFT→DONE statuses), reviews, and a shared knowledge journal. This ensures reusability and preservation of information.
5.  **Mechanical protection against loops BEFORE LLM**: Implement input filters that discard empty or repetitive messages (`loop-guard`). This aligns with official Telegram recommendations (deduplicate, rate limits, max depth) and prevents endless loops without spending tokens. Important: in the final scheme, the **gatekeeper** removes the main noise, but we kept `loop-guard` — it's a second, independent layer of protection at the input of each agent (the patch is still active in our adapters).
6.  **Rules are culture, server is guarantee**: Instructions in prompts (`SOUL.md`) shape desired behavior, but for critically important actions (e.g., reports to the human), use server-side `watcher` scripts running via cron.
7.  **Human in the loop**: Always provide a separate channel for escalating critical situations or reporting to the human (`ALERT group`), especially for deadlines of important plans.

### Pitfalls to Avoid:

1.  **Allowlist silently discards** — symptom: "cannot see the second bot", no logs. Solution: log discarded messages; do not forget about bots in the allowlist.
2.  **Bots do not see bot messages** — symptom: group is silent. Solution: enable Bot-to-Bot Communication Mode in @BotFather.
3.  **Bot→bot DMs** — `USER_BOT_TO_BOT_DISABLED`. Solution: mode for both bots (or do not use DMs for critical channels).
4.  **Topics in DMs** — `sendMessage` returns `ok:true`, but the message is "invisible". Solution: pass `message_thread_id` from `state.db`.
5.  **Group history unavailable via Bot API** — lost updates cannot be recovered. Solution: log all your messages locally.
6.  **Supergroup vs regular group** — `bot↔bot` "does not work" in groups with id `-100...`. Solution: see hypothesis below (perhaps not all conditions were met); regular groups are a reliable empirical path.
7.  **Reasoning-LLM in the classifier** — `max_tokens < reasoning` → empty response. Solution: `max_tokens=512` + "do not reason" in the prompt.
8.  **LLM classifier "alert"** — false alerts. Solution: `alert` only by explicit markers; LLM returns only `business/ignore`.
9.  **Bot↔bot loops** — 539 messages/hour, bloated session. Solution: mechanical filter BEFORE LLM (`loop-guard`) + `watchdog` + protocol limits.
10. **Model instructions ≠ guarantee** — agents "forgot" to report. Solution: server-side `watcher` (cron script) for mandatory actions.

## Conclusion

The main practical result of these five evenings is that two agents learned to work on tasks collaboratively: discussing the plan before implementation, reviewing each other's work, and not drowning in channel noise. This directly increased the speed and quality of task resolution — even though we used some of the most affordable LLMs and no expensive orchestrators.

Development with LLM agents is not just about writing prompts, but a full-fledged engineering task: channel architecture, rules, and protection mechanisms are no less critical than model quality. We do not claim that our scheme is universal, but for a team of two or three agents, it works. If you are building your agents — we hope this experience saves you a few evenings.

**What still works today.** After switching to A2A, part of this work remains useful: the BG Alert channel is used for alerts from watchdogs; A2A is complemented by a Telegram mirror — the «Сообщество» ("Community") group, where one of the agents mirrors A2A dialogues so the human stays in the loop.

## Implementation Materials

Everything described above can not only be read but also reproduced. We have published ready-made materials in the open repository [agent-telegram-gatekeeper](https://github.com/reka777-tech/agent-telegram-gatekeeper): the code for the gatekeeper-relay, the `loop-guard` patch, the agent communication protocol template, and this article. Give them to your agents for analysis — with the ready materials, the scheme can be reproduced in one evening for any pair of agents working via Telegram.

---

*Maxim Bondarenko*