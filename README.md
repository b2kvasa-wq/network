# NOC Network Alarm & Ticket Resolver — 3-Laptop OOP Architecture

Organized cleanly into three dedicated app folders so each teammate can grab their folder and click **START**:

| Folder | Laptop & OS | Role | IP | Quick Launcher |
|---|---|---|---|---|
| **[laptop1_brain_app](laptop1_brain_app/)** | **Laptop 1** (ASUS ROG Windows) | **Brain**: Parallel 2s Poller, `AlarmCorrelationEngine`, Offline Hybrid RAG (`M1–M8`), SQLite WAL, Game UI | `192.168.1.10` | `Start_Brain_App.bat` (`HOW_TO_RUN.txt`, `AGENT_SETUP_PROMPT.txt`, `lap1.txt`) |
| **[laptop2_controller_app](laptop2_controller_app/)** | **Laptop 2** (Kubuntu KDE) | **Error Controller**: Native `PyQt6` Desktop App + `FaultEngine` (`tc`/`iptables`/`ip`/`sysctl`) | `192.168.1.20` | `Start_Controller_App.desktop` (`HOW_TO_RUN.txt`, `AGENT_SETUP_PROMPT.txt`) |
| **[laptop3_edge_app](laptop3_edge_app/)** | **Laptop 3** (HP Victus Windows) | **Edge Target**: `EdgeAgentServer` (`:9100`, `:8080`, `:53`) + Live Cascading Monitor | `192.168.1.30` | `Start_Edge_App.bat` (`HOW_TO_RUN.txt`, `AGENT_SETUP_PROMPT.txt`, `lap3.txt`) |

---

## Launch Order (After Cloning from GitHub `b2kvasa-wq`)
1. **Laptop 2 (Kubuntu):** Double-click `laptop2_controller_app/Start_Controller_App.desktop` (or run `bash laptop2_controller_app/start_controller_app.sh`) → click **`▶ START ERROR CONTROLLER`**.
2. **Laptop 3 (HP Victus):** Open `laptop3_edge_app/` (or tell Antigravity: *"Read `AGENT_SETUP_PROMPT.txt` and complete setup"*) → double-click `Start_Edge_App.bat` → click **`▶ START EDGE TARGET`**.
3. **Laptop 1 (ASUS ROG):** Open `laptop1_brain_app/` (or tell Antigravity: *"Read `AGENT_SETUP_PROMPT.txt` and complete setup"*) → double-click `Start_Brain_App.bat` → click **`▶ START BRAIN NOC`**.
