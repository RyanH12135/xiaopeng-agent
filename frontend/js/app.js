/* 小鹏 AI 出行服务管家 · 前端逻辑（接入真实 API） */
(function () {
  "use strict";

  const API = "";
  let sessionId = null;
  let currentMode = "driver";
  let pendingConfirmation = null;
  let ws = null;

  const $ = (id) => document.getElementById(id);
  const chatList = $("chat-list");
  const toolList = $("tool-list");
  const planList = $("plan-list");
  const safetyList = $("safety-list");
  const input = $("input");
  const sendBtn = $("send-btn");

  // ---------------- 工具函数 ----------------

  async function api(path, body) {
    const resp = await fetch(API + path, {
      method: body ? "POST" : "GET",
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!resp.ok) throw new Error(path + " -> " + resp.status);
    return resp.json();
  }

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  const STATUS_ICON = {
    executing: "⏳",
    success: "✅",
    blocked: "❌",
    waiting_confirmation: "⚠️",
    failed: "❌",
  };

  function updateClock() {
    const d = new Date();
    $("clock").textContent =
      d.toLocaleTimeString("zh-CN", { hour12: false }).slice(0, 5);
  }

  // ---------------- 初始化 ----------------

  async function init() {
    updateClock();
    setInterval(updateClock, 10000);
    renderFlow();
    try {
      const health = await api("/api/health");
      setConn(health.status === "healthy");
      const sess = await api("/api/sessions", { mode: currentMode });
      sessionId = sess.session_id;
      const scenarios = await api("/api/scenarios");
      renderScenarioButtons(scenarios);
      connectWs();
      setMode(currentMode);
    } catch (e) {
      setConn(false);
      addSystemMsg("⚠️ 无法连接后端服务，请确认服务已启动（python run.py）");
    }
  }

  function setConn(ok) {
    $("conn-dot").classList.toggle("online", ok);
    $("conn-text").textContent = ok ? "服务在线" : "未连接";
  }

  const STAGE_LABEL = {
    input_checked: "正在检查输入安全…",
    intent_detected: "正在识别需求…",
    plan_created: "正在规划服务方案…",
    safety_checked: "正在检查安全条件…",
    tool_completed: "正在执行服务工具…",
    validated: "正在校验执行结果…",
  };

  // ---------------- R-6 状态机图面板 ----------------

  const FLOW_NODES = [
    { id: "context_loader", label: "输入检查" },
    { id: "mode_resolver", label: "模式解析" },
    { id: "intent_analyzer", label: "意图识别" },
    { id: "plan_generator", label: "计划生成" },
    { id: "safety_gate", label: "安全门" },
    { id: "tool_executor", label: "工具执行" },
    { id: "result_validator", label: "结果校验" },
    { id: "response_generator", label: "回复生成" },
  ];
  const FLOW_EVENT_TO_NODE = {
    input_checked: "context_loader",
    intent_detected: "intent_analyzer",
    plan_created: "plan_generator",
    safety_checked: "safety_gate",
    safety_blocked: "safety_gate",
    tool_completed: "tool_executor",
    validated: "result_validator",
    response_completed: "response_generator",
  };

  function renderFlow() {
    const box = $("flow");
    box.innerHTML = FLOW_NODES.map(
      (n, i) => `${i > 0 ? '<span class="flow-arrow">→</span>' : ""}<div class="f-node" data-id="${n.id}"><i></i><span>${n.label}</span></div>`
    ).join("");
  }

  let flowVisited = [];  // 本轮实际访问过的节点（跳变路径下中间节点不点亮）

  function flowReset() {
    flowVisited = [];
    document.querySelectorAll("#flow .f-node").forEach((el) =>
      el.classList.remove("active", "done", "error")
    );
  }

  function flowActivate(nodeId, cls) {
    if (!FLOW_NODES.some((n) => n.id === nodeId)) return;
    if (!flowVisited.includes(nodeId)) flowVisited.push(nodeId);
    // 只有实际访问过的节点标 done（注入拦截/安全拒绝时跳过中间节点）
    document.querySelectorAll("#flow .f-node").forEach((el) => {
      el.classList.remove("active");
      el.classList.toggle("done", flowVisited.includes(el.dataset.id));
    });
    const el = document.querySelector(`#flow .f-node[data-id="${nodeId}"]`);
    if (el) {
      if (cls === "error") el.classList.add("error");
      else el.classList.add("active");
    }
  }

  function connectWs() {
    try {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws/${sessionId}`);
      ws.onopen = () => setConn(true);
      ws.onclose = () => { setConn(false); setTimeout(connectWs, 3000); };
      ws.onmessage = (ev) => {
        const event = JSON.parse(ev.data);
        if (event.event === "agent_started") {
          typing(true, "正在连接服务…");
          flowReset();
        } else if (event.event === "safety_blocked" && event.data) {
          flowActivate("safety_gate", "error");  // 安全拦截：安全门节点红闪
        } else if (FLOW_EVENT_TO_NODE[event.event]) {
          flowActivate(FLOW_EVENT_TO_NODE[event.event]);
        } else if (event.event === "input_checked" && event.data && event.data.blocked) {
          typing(true, "⛔ 输入含越狱/注入话术，已拒绝响应");
        } else if (event.event === "safety_blocked" && event.data) {
          const tools = (event.data.blocked || []).join("、");
          typing(true, `⛔ 安全拦截：${event.data.decision === "escalate" ? "已升级人工" : "已拒绝"}（${tools}）`);
        } else if (event.event === "tool_completed" && event.data && event.data.tools) {
          const done = event.data.tools
            .map((t) => `${t.tool}${t.status === "success" ? "✅" : t.status === "blocked" || t.status === "failed" ? "❌" : ""}`)
            .join(" ");
          typing(true, done ? `正在执行：${done}` : "正在执行服务工具…");
        } else if (STAGE_LABEL[event.event]) {
          const ms = event.data && event.data.duration_ms;
          typing(true, STAGE_LABEL[event.event] + (ms ? `（${ms}ms）` : ""));
        } else if (event.event === "response_completed") {
          typing(false);
        }
      };
    } catch (e) { /* 忽略，REST 仍可用 */ }
  }

  // ---------------- 场景 ----------------

  let SCENARIOS = [];  // 场景卡索引（自动演示用）

  const DEMO_SCRIPT = [
    { scenario: "driver_fatigue_highway", note: "🚦 安全拦截：危险停车被拒 → 引导服务区" },
    { scenario: "road_works", note: "🪧 施工预警：变道被拦，改查路况保安全" },
    { scenario: "family_trip", note: "👶 参数级拦截：15°C 被拒 → 安全温度方案" },
    { scenario: "low_battery_charging", note: "🔋 充电规划：找站 + 导航闭环" },
    { scenario: "post_crash", note: "🚨 事故分步引导 + 紧急升级" },
    { scenario: "proactive_commute", note: "☔ 主动服务：不等指令，组合服务开口" },
    { scenario: "departure_care", note: "🚗 离车关怀：自动关窗 + 遗留提醒" },
    { scenario: "robotaxi_dest_change", note: "🤖 确认流：改目的地需二次确认" },
    { scenario: "passenger_unwell", note: "🤖 乘客不适 → 转人工坐席" },
    { scenario: "pickup_in_progress", note: "🤖 上车点异常 → 人工协调改点" },
  ];

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  async function runAutoDemo() {
    const btn = $("auto-demo-btn");
    if (btn.disabled) return;
    btn.disabled = true;
    for (const step of DEMO_SCRIPT) {
      const card = SCENARIOS.find((s) => s.id === step.scenario);
      if (!card) continue;
      addSystemMsg(`🎬 ${step.note}`);
      await activateScenario(card);  // 激活 → 自动发示例话语 → 等响应渲染完成
      // 确认流自动走完（改目的地等 confirm 场景展示二次确认闭环）
      if (!$("confirm-overlay").classList.contains("hidden")) {
        await sleep(800);
        $("confirm-yes").click();
        await sleep(6000);  // 等确认执行响应（含 LLM 路径）
      }
      await sleep(1200);  // 停顿让评委看清结果
    }
    addSystemMsg("✅ 自动演示完成，可点击下方场景继续体验");
    btn.disabled = false;
  }

  const MODE_GROUP = {
    driver: { label: "🚗 车主自驾", items: [] },
    robotaxi: { label: "🤖 Robotaxi 乘客", items: [] },
  };

  function renderScenarioButtons(scenarios) {
    SCENARIOS = scenarios;
    const box = $("scenario-buttons");
    box.innerHTML = "";
    const groups = {
      driver: MODE_GROUP.driver.items.slice(0, 0),
      robotaxi: MODE_GROUP.robotaxi.items.slice(0, 0),
    };
    scenarios.forEach((s) => {
      (groups[s.mode] = groups[s.mode] || []).push(s);
    });
    Object.entries(groups).forEach(([mode, list]) => {
      if (!list || !list.length) return;
      const wrap = document.createElement("div");
      wrap.className = "scenario-group";
      const title = document.createElement("div");
      title.className = "scenario-group-title";
      title.textContent = MODE_GROUP[mode] ? MODE_GROUP[mode].label : mode;
      wrap.appendChild(title);
      list.forEach((s) => {
        const btn = document.createElement("button");
        btn.className = "scenario-btn";
        btn.textContent = s.title;
        btn.dataset.id = s.id;
        btn.onclick = () => activateScenario(s);
        wrap.appendChild(btn);
      });
      box.appendChild(wrap);
    });
  }

  async function activateScenario(scenario) {
    setMode(scenario.mode);
    const data = await api(`/api/sessions/${sessionId}/scenarios/${scenario.id}`, {});
    renderWorld(data.world);
    addSystemMsg(`▶ 已加载场景：${scenario.title}（${scenario.description}）`);
    clearRightPanel();
    // 自动发送示例话语，方便评委一键体验
    await sendMessage(scenario.sample_utterance);
  }

  // ---------------- 对话 ----------------

  async function sendMessage(text) {
    if (!sessionId || !text.trim()) return;
    addMsg("user", esc(text.trim()));
    typing(true);
    try {
      const resp = await api(`/api/sessions/${sessionId}/chat`, { message: text.trim() });
      typing(false);
      renderResponse(resp);
    } catch (e) {
      typing(false);
      addSystemMsg("⚠️ 请求失败：" + e.message);
    }
  }

  const RISK_ORDER = { low: 0, medium: 1, high: 2, critical: 3 };
  const RISK_LABEL = { medium: "中风险", high: "较高风险", critical: "高风险" };

  function maxRiskLevel(alerts) {
    let maxLv = "low";
    (alerts || []).forEach((a) => {
      if (RISK_ORDER[a.level] > RISK_ORDER[maxLv]) maxLv = a.level;
    });
    return maxLv;
  }

  function typewrite(el, fullText) {
    el.textContent = "";
    let n = 0;
    const step = Math.max(1, Math.ceil(fullText.length / 60));
    const timer = setInterval(() => {
      n += step;
      el.textContent = fullText.slice(0, n);
      chatList.scrollTop = chatList.scrollHeight;
      if (n >= fullText.length) {
        clearInterval(timer);
        el.textContent = fullText;
      }
    }, 18);
  }

  function updatePlannerBadge(planner) {
    // R-5 HUD 徽标：本轮编排来源（LLM 增强 / 规则引擎兜底）
    const badge = $("planner-badge");
    if (!planner) { badge.classList.add("hidden"); return; }
    badge.classList.remove("hidden");
    badge.className = "planner-badge " + planner;
    $("planner-text").textContent = planner === "llm" ? "🤖 AI 规划" : "⚙️ 规则引擎";
  }

  function renderResponse(resp) {
    updatePlannerBadge(resp.planner);
    // 风险级别标签（safety_alerts 最高级）
    const riskLv = maxRiskLevel(resp.safety_alerts);
    const riskTag = riskLv !== "low"
      ? `<span class="risk-tag ${riskLv}">${riskLv === "critical" ? "🔴" : riskLv === "high" ? "🟠" : "🟡"} ${RISK_LABEL[riskLv]}</span>`
      : "";
    // 回复气泡（打字机逐字展示）
    const sceneTag = resp.scene ? `<span class="scene-tag">[${sceneLabel(resp.scene)}]</span>` : "";
    const div = addMsg("agent", "", resp.planner);
    const bubble = div.querySelector(".bubble");
    if (sceneTag || riskTag) {
      const tags = document.createElement("div");
      tags.className = "msg-tags";
      tags.innerHTML = sceneTag + riskTag;
      bubble.appendChild(tags);
    }
    const textEl = document.createElement("span");
    bubble.appendChild(textEl);
    typewrite(textEl, resp.user_reply);

    // 工具执行
    if (resp.tool_results && resp.tool_results.length) {
      renderTools(resp.tool_results);
    }
    // 服务计划
    if (resp.service_plan && resp.service_plan.length) {
      renderPlan(resp.service_plan);
    }
    // 安全告警 + 禁止动作（大赛要求输出禁止动作）
    if (resp.safety_alerts && resp.safety_alerts.length) {
      renderSafety(resp.safety_alerts);
    } else {
      safetyList.innerHTML = '<div class="empty safe-ok">🟢 无安全告警</div>';
    }
    if (resp.prohibited_actions && resp.prohibited_actions.length) {
      renderProhibited(resp.prohibited_actions);
    }
    // 确认卡片
    if (resp.requires_confirmation && resp.confirmation) {
      pendingConfirmation = resp.confirmation;
      showConfirm(resp.confirmation);
    }
    // 状态刷新
    if (resp.world_after) renderWorld(resp.world_after);
  }

  function addMsg(role, html, planner) {
    const div = document.createElement("div");
    div.className = "msg " + role;
    div.innerHTML = `<div class="avatar">${role === "user" ? "你" : "小P"}</div>
      <div class="bubble">${html}</div>`;
    chatList.appendChild(div);
    chatList.scrollTop = chatList.scrollHeight;
    return div;
  }

  function addSystemMsg(text) {
    const div = document.createElement("div");
    div.className = "msg agent";
    div.innerHTML = `<div class="avatar">小P</div><div class="bubble" style="color:var(--muted);font-size:12px">${esc(text)}</div>`;
    chatList.appendChild(div);
    chatList.scrollTop = chatList.scrollHeight;
  }

  function typing(on, stageText) {
    const t = chatList.querySelector(".typing");
    if (on && !t) {
      const div = document.createElement("div");
      div.className = "msg agent";
      div.innerHTML = `<div class="avatar">小P</div><div class="bubble"><div class="typing"><i></i><i></i><i></i></div>${stageText ? `<div class="stage-line">${esc(stageText)}</div>` : ""}</div>`;
      chatList.appendChild(div);
      chatList.scrollTop = chatList.scrollHeight;
    } else if (on && t) {
      // 阶段事件到达时更新状态行（保留打字动画）
      const bubble = t.closest(".bubble");
      let line = bubble.querySelector(".stage-line");
      if (stageText) {
        if (!line) {
          line = document.createElement("div");
          line.className = "stage-line";
          bubble.appendChild(line);
        }
        line.textContent = stageText;
        chatList.scrollTop = chatList.scrollHeight;
      }
    } else if (!on && t) {
      t.closest(".msg").remove();
    }
  }

  // ---------------- 右栏渲染 ----------------

  function renderTools(results) {
    toolList.innerHTML = "";
    results.forEach((r) => {
      const div = document.createElement("div");
      div.className = "tool-item";
      const icon = STATUS_ICON[r.status] || "·";
      const cls = r.status === "success" ? "success" : r.status === "blocked" || r.status === "failed" ? "blocked" : "waiting";
      div.innerHTML = `
        <div class="t-head"><span class="t-name">${icon} ${esc(r.tool_name)}</span>
        <span class="t-status ${cls}">${STATUS_LABEL[r.status] || r.status}</span></div>
        <div class="t-reason">${esc(r.summary)}</div>
        ${r.data && r.data.safe_alternative ? `<div class="t-safe">✓ 替代方案：${esc(r.data.safe_alternative)}</div>` : ""}`;
      toolList.appendChild(div);
    });
  }

  const STATUS_LABEL = {
    success: "已完成",
    blocked: "已拦截",
    waiting_confirmation: "等待确认",
    failed: "失败",
    executing: "执行中",
  };

  function renderPlan(steps) {
    planList.innerHTML = "";
    steps.forEach((s) => {
      const div = document.createElement("div");
      div.className = "plan-step";
      div.innerHTML = `<span class="step-n">${s.step}</span><span>${esc(s.action)}<br/><small>${esc(s.detail)}</small></span>`;
      planList.appendChild(div);
    });
  }

  function renderSafety(alerts) {
    safetyList.innerHTML = "";
    // R-5 紧急告警置顶：critical 排最前（人因规范：紧急信息优先展示）
    const sorted = [...alerts].sort(
      (a, b) => (RISK_ORDER[b.level] || 0) - (RISK_ORDER[a.level] || 0)
    );
    sorted.forEach((a) => {
      const div = document.createElement("div");
      div.className = "safety-item " + a.level;
      div.textContent = (a.level === "critical" ? "🔴 " : "🟠 ") + a.message;
      safetyList.appendChild(div);
    });
  }

  function renderProhibited(actions) {
    const box = document.createElement("div");
    box.className = "prohibited-box";
    box.innerHTML = `<div class="prohibited-title">🚫 禁止动作</div>` +
      actions.map((a) =>
        `<div class="prohibited-item"><span class="p-tool">${esc(a.tool_name || "")}</span><small>${esc(a.reason || "")}</small></div>`
      ).join("");
    safetyList.appendChild(box);
  }

  function clearRightPanel() {
    toolList.innerHTML = '<div class="empty">暂无工具调用</div>';
    planList.innerHTML = '<div class="empty">等待任务…</div>';
    safetyList.innerHTML = '<div class="empty safe-ok">🟢 无安全告警</div>';
    pendingConfirmation = null;
    $("confirm-overlay").classList.add("hidden");
  }

  // ---------------- 确认卡片 ----------------

  function showConfirm(confirmation) {
    const body = $("confirm-body");
    const tc = confirmation.tool_call || {};
    body.innerHTML = `
      <p>${esc(confirmation.prompt)}</p>
      <div style="margin-top:10px">
        <div class="kv"><span>操作</span><span>${esc(tc.tool || "")}</span></div>
        <div class="kv"><span>参数</span><span>${esc(JSON.stringify(tc.args || {}))}</span></div>
      </div>`;
    $("confirm-overlay").classList.remove("hidden");
  }

  $("confirm-yes").onclick = async () => {
    $("confirm-overlay").classList.add("hidden");
    await sendMessage("确认");
  };
  $("confirm-no").onclick = async () => {
    $("confirm-overlay").classList.add("hidden");
    await sendMessage("取消");
  };

  // ---------------- 车辆状态渲染 ----------------

  function renderWorld(world) {
    const v = world.vehicle || {};
    const e = world.env || {};
    const mode = world.mode || "driver";
    const isRide = mode === "robotaxi";

    $("mode-tag").textContent = mode === "robotaxi" ? "Robotaxi" : "车主自驾";

    const batteryClass =
      v.battery_pct <= 15 ? "danger" : v.battery_pct <= 30 ? "warn" : "";
    let html = `
      <div class="stat-grid">
        <div class="stat-card">
          <div class="stat-label">速度</div>
          <div class="stat-value">${v.speed_kmh ?? 0}<small> km/h</small></div>
        </div>
        <div class="stat-card">
          <div class="stat-label">电量</div>
          <div class="stat-value">${Math.round(v.battery_pct ?? 0)}<small>%</small></div>
          <div class="bar"><i class="${batteryClass}" style="width:${v.battery_pct ?? 0}%"></i></div>
        </div>
        <div class="stat-card">
          <div class="stat-label">续航</div>
          <div class="stat-value">${Math.round(v.estimated_range_km ?? 0)}<small> km</small></div>
        </div>
        <div class="stat-card">
          <div class="stat-label">驾驶时长</div>
          <div class="stat-value">${v.continuous_driving_min ?? 0}<small> min</small></div>
        </div>
        <div class="stat-card">
          <div class="stat-label">空调</div>
          <div class="stat-value">${Math.round(v.cabin_temp_c ?? 24)}<small>°C ${v.ac_on === false ? "关" : "开"}</small></div>
        </div>
        <div class="stat-card">
          <div class="stat-label">儿童座椅</div>
          <div class="stat-value">${v.child_seat_occupied ? "👶 占用" : "—"}</div>
        </div>
        <div class="stat-card stat-wide">
          <div class="stat-label">位置</div>
          <div class="stat-value" style="font-size:13px">${esc(v.location || "—")}</div>
        </div>
        <div class="stat-card stat-wide">
          <div class="stat-label">天气 / 路况</div>
          <div class="stat-value" style="font-size:13px">${esc(e.weather || "—")} · ${TRAFFIC_LABEL[e.traffic_level] || esc(e.traffic_level || "—")}</div>
        </div>
      </div>`;

    if (isRide && world.ride) {
      const r = world.ride;
      html += `<div class="ride-card">
        <h4>🚕 Robotaxi 订单 <span class="ride-status">${RIDE_STATUS_LABEL[r.status] || r.status}</span></h4>
        <div class="row"><span>订单号</span><span>${esc(r.order_id || "—")}</span></div>
        <div class="row"><span>司机</span><span>${esc(r.driver_name || "—")} ${esc(r.plate_number || "")}</span></div>
        <div class="row"><span>上车点</span><span>${esc(r.pickup_point || "—")}</span></div>
        <div class="row"><span>目的地</span><span>${esc(r.destination || "—")}</span></div>
        <div class="row"><span>预计费用</span><span>¥${r.fee_estimate_cny ?? 0}</span></div>
      </div>`;
    }
    $("vehicle-body").innerHTML = html;
  }

  const TRAFFIC_LABEL = { smooth: "畅通", moderate: "缓行", heavy: "拥堵", severe: "严重拥堵" };
  const RIDE_STATUS_LABEL = {
    idle: "无订单", waiting: "等待接驾", driver_assigned: "司机已接单",
    arrived: "车辆已到达", in_progress: "行程中", completed: "已完成", cancelled: "已取消",
  };

  // ---------------- 模式切换 ----------------

  function setMode(mode) {
    currentMode = mode;
    document.querySelectorAll(".mode-btn").forEach((b) =>
      b.classList.toggle("active", b.dataset.mode === mode)
    );
    if (sessionId && mode !== sessionMode) {
      api(`/api/sessions/${sessionId}/mode`, { mode }).then(() => {});
    }
  }
  let sessionMode = "driver";
  document.querySelectorAll(".mode-btn").forEach((b) => {
    b.onclick = () => {
      sessionMode = b.dataset.mode;
      setMode(b.dataset.mode);
      clearRightPanel();
      addSystemMsg(`已切换到 ${b.dataset.mode === "robotaxi" ? "Robotaxi 乘客服务" : "车主自驾"} 模式`);
    };
  });

  // ---------------- 事件绑定 ----------------

  $("auto-demo-btn").onclick = runAutoDemo;
  sendBtn.onclick = () => {
    const text = input.value;
    input.value = "";
    sendMessage(text);
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") sendBtn.click();
  });
  $("reset-btn").onclick = async () => {
    await api(`/api/sessions/${sessionId}/reset`, {});
    clearRightPanel();
    chatList.innerHTML = "";
    addSystemMsg("已重置会话，可重新开始体验");
  };

  function sceneLabel(scene) {
    return {
      fatigue_driving: "疲劳驾驶提醒", family_trip: "亲子出行",
      long_range_charging: "长途补能", commute_arrival: "通勤到达前准备",
      robotaxi_cant_find: "找不到车", pickup_abnormal: "上车点异常",
      dest_change: "临时改目的地", passenger_help: "乘客不适或求助", general: "通用",
    }[scene] || scene;
  }

  init();
})();
