<div align="center">

  <img src="https://capsule-render.vercel.app/api?type=rect&color=0:00f2fe,100:4facfe&height=180&section=header&text=ARIA%20v12&fontSize=60&fontColor=fff&animation=twinkling&desc=Local-First%20Autonomous%20Agentic%20OS%20for%20Linux&descSize=18&descAlignColor=ffffff&descAlign=50" width="100%" alt="ARIA v12 Banner" />

  <br/><br/>

  <p align="center">
    <img src="https://img.shields.io/badge/Architecture-Autonomous_Agentic_OS-00f2fe?style=for-the-badge&logo=linux&labelColor=0d1117" />
    <img src="https://img.shields.io/badge/LLM-qwen3.5:4b_Ollama-7f00ff?style=for-the-badge&logo=ollama&labelColor=0d1117" />
    <img src="https://img.shields.io/badge/Acceleration-ROCm_AMD_RX_6600-ff007f?style=for-the-badge&logo=amd&labelColor=0d1117" />
    <img src="https://img.shields.io/badge/Tests-314%2F314_Passed-00c853?style=for-the-badge&logo=pytest&labelColor=0d1117" />
  </p>

</div>

---

### 🌐 System Overview

**ARIA v12** (Autonomous Responsive Intelligence Agent) is a local-first, self-contained agentic operating system for Linux. Engineered for high performance on consumer hardware, ARIA operates entirely on-device with zero external API dependencies.

```mermaid
graph TD
    User([User Request]) --> Exec[Executive Layer]
    Exec --> Memory[Memory Tree Router]
    Memory --> P1[Persona 1: System Admin]
    Memory --> P2[Persona 2: Code Architect]
    Memory --> P3[Persona 3: Security Analyst]
    Memory --> P4[Persona 4: Data Engineer]
    Memory --> P5[Persona 5: Automation Daemon]
    Memory --> P6[Persona 6: Integrations Engine]
    Memory --> P7[Persona 7: Research Specialist]
    P1 & P2 & P3 & P4 & P5 & P6 & P7 --> LLM[Local Ollama / ROCm LLM Core]
```

### ✨ Key Features

- 🧠 **Memory Tree Architecture**: Multi-tiered contextual long-term & short-term memory node structure.
- ⚡ **Single LLM Engine**: Optimized for `qwen3.5:4b` on Ollama + ROCm (8GB VRAM footprint).
- 👥 **7 Specialist Personas**: Dynamic task dispatch across specialized sub-agents.
- 📬 **Native Integrations**: Native Linux CLI, Gmail API, GitHub API, and background daemons.
- 🔄 **Self-Improvement Daemon**: Automatic background regression testing and prompt optimization.
- 🛡️ **314/314 Verified Unit & E2E Tests**.

---

### 💻 Quick Start

```bash
# Clone repository
git clone https://github.com/GamerX3560/Aria-V12.git
cd Aria-V12

# Install dependencies & run test suite
pip install -r requirements.txt
pytest tests/

# Launch ARIA v12 Executive Shell
python3 -m aria_v12.main
```

<div align="center">
  <sub>Crafted with ❤️ by <a href="https://github.com/GamerX3560">GamerX3560</a></sub>
</div>
