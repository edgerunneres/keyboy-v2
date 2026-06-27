// Global State
let currentCourseId = null;
let currentQuestions = [];
let currentFlashcardIndex = 0;
let llmSettings = null;
let coursesById = new Map();
let currentTimeMode = 'normal';
let lastJobRequest = null;
const pendingReviewSubmissions = new Set();

const DEFAULT_LLM_PRESETS = {
    dashscope: {
        label: '阿里云百炼 / 通义千问',
        base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        model: 'qwen-plus'
    },
    openai: {
        label: 'OpenAI Compatible',
        base_url: 'https://api.openai.com/v1',
        model: 'gpt-4o-mini'
    },
    custom: {
        label: '自定义 OpenAI-compatible',
        base_url: '',
        model: ''
    }
};

// Init
document.addEventListener('DOMContentLoaded', () => {
    setShellMode('home');
    loadCourses();
    loadLLMSettings();
    setupNavigation();
    setupForms();
    setupHomeMotion();
    window.addEventListener('resize', () => {
        document.querySelectorAll('.topic-folder[open]').forEach(positionTopicFolderPopover);
    });
});

function setupHomeMotion() {
    const home = document.querySelector('.home-page');
    if (!home || !window.matchMedia('(pointer: fine)').matches) return;

    let dragState = null;
    let dragX = 0;
    let dragY = 0;
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const isInteractive = target => Boolean(target.closest('button, select, input, textarea, a, label, summary'));

    const updatePointer = event => {
        const rect = home.getBoundingClientRect();
        const localX = event.clientX - rect.left;
        const localY = event.clientY - rect.top;
        const x = (localX / rect.width - 0.5) * 18;
        const y = (localY / rect.height - 0.5) * 18;
        home.style.setProperty('--pointer-x', `${x}px`);
        home.style.setProperty('--pointer-y', `${y}px`);
        home.style.setProperty('--word-x', `${x * -0.55}px`);
        home.style.setProperty('--word-y', `${y * -0.55}px`);
        home.style.setProperty('--cursor-x', `${localX}px`);
        home.style.setProperty('--cursor-y', `${localY}px`);
        home.classList.add('is-pointer-active');

        if (dragState && dragState.pointerId === event.pointerId) {
            const deltaX = Math.max(-90, Math.min(90, event.clientX - dragState.startX));
            const deltaY = Math.max(-60, Math.min(60, event.clientY - dragState.startY));
            dragX = dragState.baseX + deltaX;
            dragY = dragState.baseY + deltaY;
            home.style.setProperty('--drag-x', `${dragX}px`);
            home.style.setProperty('--drag-y', `${dragY}px`);
            home.style.setProperty('--grid-drag-x', `${dragX * 0.25}px`);
            home.style.setProperty('--grid-drag-y', `${dragY * 0.25}px`);
        }
    };

    const addClickPulse = event => {
        if (reducedMotion) return;
        const rect = home.getBoundingClientRect();
        const pulse = document.createElement('span');
        pulse.className = 'home-interaction-pulse';
        pulse.style.left = `${event.clientX - rect.left}px`;
        pulse.style.top = `${event.clientY - rect.top}px`;
        home.appendChild(pulse);
        pulse.addEventListener('animationend', () => pulse.remove(), { once: true });
    };

    home.addEventListener('pointermove', (event) => {
        updatePointer(event);
    });

    home.addEventListener('pointerdown', event => {
        if (event.button !== 0 || isInteractive(event.target)) return;
        event.preventDefault();
        dragState = {
            pointerId: event.pointerId,
            startX: event.clientX,
            startY: event.clientY,
            baseX: dragX,
            baseY: dragY
        };
        home.setPointerCapture(event.pointerId);
        home.classList.add('is-dragging');
        updatePointer(event);
    });

    home.addEventListener('pointerup', event => {
        if (!dragState || dragState.pointerId !== event.pointerId) return;
        const distance = Math.hypot(event.clientX - dragState.startX, event.clientY - dragState.startY);
        if (distance < 8) addClickPulse(event);
        dragState = null;
        home.classList.remove('is-dragging');
        if (home.hasPointerCapture(event.pointerId)) home.releasePointerCapture(event.pointerId);
    });

    home.addEventListener('pointercancel', event => {
        dragState = null;
        home.classList.remove('is-dragging');
        if (home.hasPointerCapture(event.pointerId)) home.releasePointerCapture(event.pointerId);
    });

    home.addEventListener('pointerenter', event => {
        updatePointer(event);
    });

    home.addEventListener('pointerleave', () => {
        if (dragState) return;
        home.style.setProperty('--pointer-x', '0px');
        home.style.setProperty('--pointer-y', '0px');
        home.style.setProperty('--word-x', '0px');
        home.style.setProperty('--word-y', '0px');
        home.classList.remove('is-pointer-active');
    });
}

// Setup Navigation & Routing
function setupNavigation() {
    document.querySelectorAll('.nav-item').forEach(item => {
        item.addEventListener('click', (e) => {
            e.preventDefault();
            const target = e.currentTarget.getAttribute('data-target');
            switchView(target);
            document.getElementById('main-sidebar').classList.remove('mobile-open');
        });
    });

    document.getElementById('btn-toggle-sidebar').addEventListener('click', () => {
        document.getElementById('main-sidebar').classList.toggle('mobile-open');
    });

    document.getElementById('course-selector').addEventListener('change', (e) => {
        currentCourseId = e.target.value;
        syncCourseSelectors(currentCourseId);
        if (currentCourseId) {
            refreshCramMode();
            switchView('dashboard');
        } else {
            refreshCramMode();
            switchView('home');
        }
    });

    const homeSelector = document.getElementById('home-course-selector');
    homeSelector.addEventListener('change', () => {
        if (homeSelector.value) enterCourse(homeSelector.value);
    });
    document.getElementById('btn-home-enter').addEventListener('click', () => {
        const courseId = homeSelector.value;
        if (courseId) enterCourse(courseId);
    });
    document.getElementById('btn-home-new-course').addEventListener('click', () => {
        document.getElementById('btn-new-course').click();
    });
    document.getElementById('btn-load-demo').addEventListener('click', loadDemoCourse);
    document.getElementById('btn-home-settings').addEventListener('click', () => {
        loadLLMSettings();
        document.getElementById('modal-settings').classList.add('active');
    });
}

async function loadDemoCourse() {
    const button = document.getElementById('btn-load-demo');
    const originalText = button.innerText;
    button.innerText = '正在载入...';
    button.disabled = true;
    try {
        const res = await fetch('/api/demo-course', { method: 'POST' });
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || '样例课程创建失败');
        await loadCourses();
        enterCourse(data.id);
    } catch (err) {
        alert(`样例课程载入失败：${err.message}`);
    } finally {
        button.innerText = originalText;
        button.disabled = false;
    }
}

function switchView(viewId) {
    if (!currentCourseId && viewId !== 'home') {
        alert("请先选择或新建一个课程！");
        switchView('home');
        return;
    }

    document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
    const target = document.getElementById(`view-${viewId}`);
    if (target) {
        target.classList.add('active');
        setActiveNav(viewId);
    }
    setShellMode(viewId === 'home' ? 'home' : 'course');

    if (viewId === 'dashboard') loadDashboard();
    else if (viewId === 'learning-loop') loadLearningLoop();
    else if (viewId === 'materials') loadMaterials();
    else if (viewId === 'mistakes') loadMistakes();
    else if (viewId === 'studio') loadStudyArtifacts();
    else if (viewId === 'exam-strategy') loadExamStrategy();
    else if (viewId === 'open-book') loadOpenBookIndex();
    else if (viewId === 'resources') loadResources();
    else if (viewId === 'knowledge-map') loadKnowledgeMap();
}

function setActiveNav(viewId) {
    const navItem = document.querySelector(`.nav-item[data-target="${viewId}"]`);
    document.querySelectorAll('.nav-item').forEach(nav => nav.classList.remove('active'));
    if (navItem) {
        navItem.classList.add('active');
        const group = navItem.closest('details');
        if (group) group.open = true;
        document.getElementById('page-title').innerText = navItem.dataset.title || navItem.innerText.replace(/^[^\s]+\s/, '');
    } else if (viewId === 'home') {
        document.getElementById('page-title').innerText = '主页';
    }
}

function setShellMode(mode) {
    document.body.classList.toggle('home-mode', mode === 'home');
}

function enterCourse(courseId) {
    if (!courseId) return;
    currentCourseId = courseId;
    syncCourseSelectors(courseId);
    refreshCramMode();
    switchView('dashboard');
}

function syncCourseSelectors(courseId) {
    document.getElementById('course-selector').value = courseId || '';
    document.getElementById('home-course-selector').value = courseId || '';
    document.getElementById('btn-delete-course').style.display = courseId ? 'inline-flex' : 'none';
}

function getCurrentCourse() {
    return coursesById.get(currentCourseId) || null;
}

function refreshCramMode(dashboardData = null) {
    const course = getCurrentCourse();
    if (!course) {
        currentTimeMode = 'normal';
        document.body.classList.remove('panic-mode', 'rescue-mode', 'cram-mode');
        return;
    }

    const urgency = getCourseUrgency(course, dashboardData);
    currentTimeMode = urgency.mode;
    document.body.classList.toggle('panic-mode', currentTimeMode === 'rescue');
    document.body.classList.toggle('rescue-mode', currentTimeMode === 'rescue');
    document.body.classList.toggle('cram-mode', currentTimeMode === 'cram');
}

function getCourseUrgency(course, dashboardData = null) {
    if (dashboardData && dashboardData.war_room && dashboardData.war_room.mode) {
        return {
            mode: dashboardData.war_room.mode,
            reason: dashboardData.war_room.headline || modeLabel(dashboardData.war_room.mode)
        };
    }
    const hours = getRemainingHours(course, dashboardData);
    if (hours === null) {
        return { mode: 'normal', reason: '未设置考试日期或剩余时间。' };
    }
    if (hours <= 24) {
        const hourLabel = `${Math.max(1, Math.ceil(hours))}小时内`;
        return { mode: 'rescue', reason: `距离考试约 ${hourLabel}，自动进入极限抢救模式。` };
    }
    if (hours <= 72) {
        return { mode: 'cram', reason: `距离考试约 ${Math.ceil(hours / 24)}天内，自动进入冲刺压缩模式。` };
    }
    return { mode: 'normal', reason: `距离考试约 ${Math.ceil(hours / 24)}天，保持常规复习模式。` };
}

function getRemainingHours(course, dashboardData = null) {
    if (dashboardData && typeof dashboardData.days_until_exam === 'number') {
        return Math.max(0, dashboardData.days_until_exam * 24);
    }

    if (course.exam_date) {
        const today = new Date();
        today.setHours(0, 0, 0, 0);
        const examDate = new Date(`${course.exam_date}T00:00:00`);
        if (!Number.isNaN(examDate.getTime())) {
            return Math.max(0, (examDate - today) / 36e5);
        }
    }

    return parseRemainingTimeToHours(course.remaining_time || '');
}

function parseRemainingTimeToHours(value) {
    const text = String(value || '').trim().toLowerCase();
    if (!text) return null;
    if (/(今天|今晚|now|today|马上|立刻)/.test(text)) return 0;
    if (/(明天|tomorrow)/.test(text)) return 24;
    if (/后天/.test(text)) return 48;

    const amount = extractDurationNumber(text);
    if (amount === null) return null;
    if (/(分钟|min)/.test(text)) return amount / 60;
    if (/(小时|hour|hr|h)/.test(text)) return amount;
    if (/(周|星期|week|w)/.test(text)) return amount * 7 * 24;
    if (/(月|month)/.test(text)) return amount * 30 * 24;
    if (/(天|日|day|d)/.test(text)) return amount * 24;
    return null;
}

function extractDurationNumber(text) {
    const match = text.match(/(\d+(?:\.\d+)?)/);
    if (match) return Number(match[1]);
    if (text.includes('半')) return 0.5;
    const chinese = text.match(/[一二两三四五六七八九十]+/);
    if (!chinese) return null;
    return chineseDurationNumber(chinese[0]);
}

function chineseDurationNumber(text) {
    const digits = { 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9 };
    if (text === '十') return 10;
    if (text.includes('十')) {
        const [tens, ones] = text.split('十');
        return (tens ? digits[tens] || 1 : 1) * 10 + (ones ? digits[ones] || 0 : 0);
    }
    return digits[text] || null;
}

async function loadLLMSettings() {
    try {
        const res = await fetch('/api/settings');
        if (!res.ok) return;
        llmSettings = await res.json();
        renderLLMSettings(llmSettings);
    } catch (err) {
        showSettingsStatus(`读取配置失败：${err.message}`, 'danger');
    }
}

async function startCourseJob(action, payload = {}, options = {}) {
    if (!currentCourseId) throw new Error('请先选择课程');
    lastJobRequest = { action, payload, options };
    showJobTray({
        label: options.label || '后台任务',
        message: '正在提交任务...',
        progress: 2,
        status: 'queued'
    });
    const res = await fetch(`/api/courses/${currentCourseId}/jobs`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ action, payload })
    });
    const job = await res.json();
    if (!res.ok || job.error) {
        showJobTray({
            label: options.label || '后台任务',
            message: job.error || '任务提交失败',
            progress: 100,
            status: 'failed'
        });
        throw new Error(job.error || '任务提交失败');
    }
    return pollJob(job.id, options);
}

async function pollJob(jobId, options = {}) {
    let job = null;
    for (;;) {
        await wait(850);
        const res = await fetch(`/api/jobs/${jobId}`);
        job = await res.json();
        if (!res.ok || job.error) {
            showJobTray({
                label: options.label || '后台任务',
                message: job.error || '任务读取失败',
                progress: 100,
                status: 'failed'
            });
            throw new Error(job.error || '任务读取失败');
        }
        showJobTray(job);
        if (job.status === 'succeeded') return job.result;
        if (job.status === 'failed') throw new Error(job.error || '任务失败');
    }
}

function wait(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

function showJobTray(job) {
    const tray = document.getElementById('job-tray');
    if (!tray) return;
    tray.classList.add('active');
    tray.classList.toggle('failed', job.status === 'failed');
    tray.classList.toggle('done', job.status === 'succeeded');
    document.getElementById('job-label').innerText = job.label || '后台任务';
    document.getElementById('job-message').innerText = job.message || job.error || '执行中';
    document.getElementById('job-message').title = job.error || job.message || '';
    document.getElementById('job-progress-bar').style.width = `${Math.max(2, Math.min(100, Number(job.progress || 0)))}%`;
    document.getElementById('btn-job-retry').style.display = job.status === 'failed' && lastJobRequest ? 'inline-flex' : 'none';
}

function renderLoadingState(message = '正在加载...', detail = '请稍等，系统正在处理课程资料。') {
    return `
        <div class="loading-state">
            <span class="loading-spinner" aria-hidden="true"></span>
            <div>
                <strong>${escapeHtml(message)}</strong>
                ${detail ? `<p>${escapeHtml(detail)}</p>` : ''}
            </div>
        </div>
    `;
}

function renderErrorState(title = '加载失败', message = '未知错误', actionHtml = '') {
    return `
        <div class="error-state">
            <strong>${escapeHtml(title)}</strong>
            <p>${escapeHtml(message || '未知错误')}</p>
            ${actionHtml}
        </div>
    `;
}

function setButtonLoading(button, loading, text) {
    if (!button) return;
    if (loading) {
        if (!button.dataset.originalText) button.dataset.originalText = button.innerText;
        button.classList.add('is-loading');
        button.disabled = true;
        if (text) button.innerText = text;
    } else {
        button.classList.remove('is-loading');
        button.disabled = false;
        button.innerText = text || button.dataset.originalText || button.innerText;
        delete button.dataset.originalText;
    }
}

async function loadResources() {
    if (!currentCourseId) return;
    try {
        const [resourcesRes, briefRes] = await Promise.all([
            fetch(`/api/courses/${currentCourseId}/resources`),
            fetch(`/api/courses/${currentCourseId}/research-brief`)
        ]);
        const data = await resourcesRes.json();
        const brief = briefRes.ok ? await briefRes.json() : null;
        renderResearchBrief(brief);
        renderResources(data, brief);
    } catch (err) {
        document.getElementById('research-brief').innerHTML = '';
        document.getElementById('resources-list').innerHTML = `<div class="glass-panel">${renderErrorState('读取研究结果失败', err.message)}</div>`;
    }
}

function renderResearchBrief(brief) {
    const root = document.getElementById('research-brief');
    if (!root) return;
    if (!brief || !brief.resource_count) {
        root.innerHTML = `
            <section class="research-brief glass-panel compact-panel">
                <div>
                    <span class="war-room-label">ONLINE RESEARCH</span>
                    <h3>还没有在线研究结论</h3>
                    <p class="text-secondary mt-4">点击“开始在线研究”，系统会按课程名、学校、知识地图和剩余时间筛选外部资料。</p>
                </div>
            </section>
        `;
        return;
    }

    const coverage = brief.coverage || [];
    const topResources = brief.top_resources || [];
    const nextActions = brief.next_actions || [];
    const meta = brief.research_meta || {};
    root.innerHTML = `
        <section class="research-hero glass-panel">
            <div>
                <span class="war-room-label">ONLINE RESEARCH</span>
                <h3>${escapeHtml(brief.course_name || '当前课程')} · 外部资料任务板</h3>
                <p class="text-secondary mt-4">${escapeHtml(brief.positioning || '网络资料只作为补充证据。')}</p>
            </div>
            <div class="research-metrics">
                <div><strong>${brief.resource_count || 0}</strong><span>候选资料</span></div>
                <div><strong>${brief.must_watch_count || 0}</strong><span>先看</span></div>
                <div><strong>${brief.optional_count || 0}</strong><span>选看</span></div>
                <div><strong>${brief.archive_count || 0}</strong><span>备查</span></div>
            </div>
        </section>

        <section class="research-grid">
            <div class="glass-panel compact-panel research-brief-card">
                <div class="index-toolbar research-panel-head">
                    <h4>推荐阅读顺序</h4>
                    ${meta.elapsed_seconds ? `<span class="pill">耗时 ${escapeHtml(meta.elapsed_seconds)}s</span>` : ''}
                </div>
                <div class="research-panel-body">
                    <div class="research-rank-list">
                        ${topResources.length ? topResources.map((item, index) => renderResearchRankItem(item, index + 1)).join('') : '<p class="text-secondary">暂无可排序资料。</p>'}
                    </div>
                </div>
                ${renderResearchPanelToggle(topResources.length)}
            </div>
            <div class="glass-panel compact-panel research-brief-card">
                <div class="index-toolbar research-panel-head">
                    <h4>考点覆盖</h4>
                </div>
                <div class="research-panel-body">
                    <div class="coverage-list">
                        ${coverage.length ? coverage.map(item => `
                            <article class="coverage-row ${item.status === '待补资源' ? 'is-missing' : ''}">
                                <div>
                                    <strong>${escapeHtml(compactText(item.topic || '考点', 18))}</strong>
                                    <small>${escapeHtml(item.importance || 'B')}级 · ${escapeHtml(item.status || '')}</small>
                                </div>
                                <span>${item.resource_count || 0}</span>
                            </article>
                        `).join('') : '<p class="text-secondary">先生成知识地图，系统才能判断外部资料覆盖哪些考点。</p>'}
                    </div>
                </div>
                ${renderResearchPanelToggle(coverage.length)}
            </div>
            <div class="glass-panel compact-panel research-brief-card">
                <div class="index-toolbar research-panel-head">
                    <h4>下一步</h4>
                </div>
                <div class="research-panel-body">
                    <div class="research-action-list">
                        ${nextActions.map(action => `
                            <button class="task-button" onclick="handleTask('${escapeHtml(action.type)}', '${escapeHtml(action.resource_id || '')}')">${escapeHtml(action.title)}</button>
                        `).join('') || '<p class="text-secondary">当前没有额外动作。</p>'}
                    </div>
                </div>
                ${renderResearchPanelToggle(nextActions.length)}
            </div>
        </section>
    `;
}

function renderResearchPanelToggle(itemCount) {
    if (itemCount <= 3) return '<span class="research-panel-toggle-spacer" aria-hidden="true"></span>';
    return '<button class="research-panel-toggle" type="button" aria-expanded="false" onclick="toggleResearchPanel(this)">展开全部</button>';
}

function toggleResearchPanel(button) {
    const panel = button.closest('.research-brief-card');
    if (!panel) return;
    const expanded = panel.classList.toggle('is-expanded');
    button.setAttribute('aria-expanded', String(expanded));
    button.innerText = expanded ? '收起' : '展开全部';
    if (!expanded) panel.querySelector('.research-panel-body').scrollTop = 0;
}

function renderResearchRankItem(item, index) {
    return `
        <article class="research-rank-item">
            <span>${String(index).padStart(2, '0')}</span>
            <div>
                <strong>${escapeHtml(item.title || '未命名资源')}</strong>
                <small>${escapeHtml(item.platform || '开放网页')} · ${escapeHtml(item.watch_priority || '备查')} · 风险 ${escapeHtml(item.risk_level || 'E')}</small>
            </div>
            <button class="btn btn-secondary" onclick="focusResourceCard('${escapeHtml(item.id || '')}')">定位</button>
        </article>
    `;
}

function renderResources(resources, brief = null) {
    const list = document.getElementById('resources-list');
    if (!resources || !resources.length) {
        list.innerHTML = `
            <div class="glass-panel resource-empty">
                <h4>还没有在线研究结果</h4>
                <p class="text-secondary mt-4">点击“开始在线研究”，系统会按当前课程、学校、考点和剩余时间筛选 B 站课程、笔记、仓库和公开网页。</p>
            </div>
        `;
        return;
    }
    list.innerHTML = resources.map(resource => {
        const topics = resource.matched_topics || safeJsonArray(resource.matched_topics_json);
        const score = Number(resource.score || 0).toFixed(0);
        return `
            <article class="glass-panel resource-card" id="resource-${escapeHtml(resource.id || '')}">
                <div class="resource-card-head">
                    <div>
                        <span class="resource-platform">${escapeHtml(resource.platform || '开放网页')}</span>
                        <h4><a href="${escapeHtml(resource.url || '#')}" target="_blank" rel="noopener noreferrer">${escapeHtml(resource.title || '未命名资源')}</a></h4>
                    </div>
                    <div class="resource-score">${score}</div>
                </div>
                <p class="resource-summary">${escapeHtml(resource.summary || '暂无摘要，打开后先看目录、发布时间和评论区。')}</p>
                <div class="pill-row">
                    <span class="pill">${escapeHtml(resource.watch_priority || '备查')}</span>
                    <span class="pill">风险 ${escapeHtml(resource.risk_level || 'E')}</span>
                    <span class="pill">${escapeHtml(resource.source_type || 'web')}</span>
                </div>
                ${topics.length ? `<div class="pill-row">${topics.map(topic => `<span class="pill">命中 ${escapeHtml(topic)}</span>`).join('')}</div>` : ''}
                <div class="resource-advice">
                    <strong>怎么用</strong>
                    <p>${escapeHtml(resource.use_case || '作为网络补充资料，不能替代老师资料。')}</p>
                    <strong>为什么推荐</strong>
                    <p>${escapeHtml(resource.reason || '')}</p>
                    <strong>下一步</strong>
                    <p>${escapeHtml(resource.recommendation || '确认有用后再加入知识库。')}</p>
                </div>
                <div class="resource-actions">
                    <a class="btn btn-secondary" href="${escapeHtml(resource.url || '#')}" target="_blank" rel="noopener noreferrer">打开</a>
                    <button class="btn btn-secondary" onclick="importResource('${escapeHtml(resource.id || '')}', this)" ${resource.id ? '' : 'disabled'}>消化入库</button>
                </div>
            </article>
        `;
    }).join('');
}

function safeJsonArray(value) {
    if (Array.isArray(value)) return value;
    if (!value) return [];
    try {
        const parsed = JSON.parse(value);
        return Array.isArray(parsed) ? parsed : [];
    } catch {
        return [];
    }
}

window.importResource = async function(resourceId, button) {
    if (!currentCourseId || !resourceId) return;
    const originalText = button.innerText;
    button.innerText = '正在消化...';
    button.disabled = true;
    try {
        const res = await fetch(`/api/courses/${currentCourseId}/resources/${resourceId}/import`, { method: 'POST' });
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || '入库失败');
        button.innerText = '已入库';
        await loadStudyArtifacts();
    } catch (err) {
        button.innerText = originalText;
        document.getElementById('artifact-status').style.display = 'block';
        document.getElementById('artifact-status').innerHTML = renderErrorState('资源入库失败', err.message);
    } finally {
        button.disabled = false;
    }
}

async function askCourseSources() {
    if (!currentCourseId) return;
    const question = document.getElementById('qa-question').value.trim();
    const target = document.getElementById('qa-result');
    if (!question) {
        target.innerHTML = '<p class="text-danger">先输入一个问题。</p>';
        return;
    }
    const button = document.getElementById('btn-ask-source');
    const originalText = button.innerText;
    button.innerText = '正在查资料...';
    button.disabled = true;
    target.innerHTML = renderLoadingState('正在查找证据', '正在从知识库、知识地图和网络研究结果中找证据。');
    try {
        const res = await fetch(`/api/courses/${currentCourseId}/ask`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ question })
        });
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || '问答失败');
        renderQAResult(data);
    } catch (err) {
        target.innerHTML = renderErrorState('回答失败', err.message);
    } finally {
        button.innerText = originalText;
        button.disabled = false;
    }
}

function renderQAResult(data) {
    const target = document.getElementById('qa-result');
    const citations = data.verified_citations || data.citations || [];
    const actions = data.next_actions || [];
    const topics = data.related_topics || [];
    const unsupported = data.unsupported_claims || [];
    target.innerHTML = `
        <div class="qa-answer-head">
            <span class="pill">可信度 ${escapeHtml(data.confidence || '低')}</span>
            <span class="pill">${data.llm_used ? '大模型回答' : '本地证据回答'}</span>
            ${data.retrieval_run_id ? `<span class="pill">检索 ${escapeHtml(String(data.retrieval_run_id).slice(0, 8))}</span>` : ''}
            ${typeof data.candidate_count === 'number' ? `<span class="pill">候选 ${data.candidate_count}</span>` : ''}
        </div>
        ${unsupported.length ? `<div class="unsupported-claims">
            <strong>需要复核</strong>
            ${unsupported.map(item => `<p>${escapeHtml(item)}</p>`).join('')}
        </div>` : ''}
        <div class="markdown-body">${marked.parse(data.answer_markdown || '')}</div>
        ${topics.length ? `<div class="pill-row">${topics.map(topic => `<span class="pill">相关 ${escapeHtml(topic)}</span>`).join('')}</div>` : ''}
        <div class="citation-list">
            <h4>核验引用</h4>
            ${citations.length ? citations.map(ref => `
                <button type="button" class="citation-card" onclick="showSourceEvidenceFromEncoded('${sourcePayload(ref)}')">
                    <span class="citation-card-head">
                        <strong>${escapeHtml(ref.weight || 'C')}级 · ${escapeHtml(ref.material || '资料')} ${escapeHtml(sourceLocation(ref))}</strong>
                        <em class="${citationStatusClass(ref)}">${escapeHtml(citationStatusLabel(ref))}</em>
                    </span>
                    <span>${escapeHtml(compactText(ref.snippet || ref.quote || '', 120))}</span>
                </button>
            `).join('') : '<p class="text-secondary">没有找到可引用的上传资料。</p>'}
        </div>
        ${actions.length ? `<div class="qa-next-actions">
            <h4>下一步</h4>
            ${actions.map(action => `<button class="task-button" onclick="handleTask('${escapeHtml(action.type)}')">${escapeHtml(action.title)}</button>`).join('')}
        </div>` : ''}
    `;
}

async function searchCourseEvidence() {
    if (!currentCourseId) return;
    const input = document.getElementById('source-search-query');
    const query = input.value.trim() || document.getElementById('qa-question').value.trim();
    const target = document.getElementById('source-search-result');
    if (!query) {
        target.innerHTML = '<p class="text-danger">先输入要定位的关键词。</p>';
        input.focus();
        return;
    }
    input.value = query;
    const button = document.getElementById('btn-search-source');
    const originalText = button.innerText;
    button.innerText = '搜索中...';
    button.disabled = true;
    target.innerHTML = renderLoadingState('正在检索证据', '正在定位课程资料、页码、片段和引用可信度。');
    try {
        const res = await fetch(`/api/courses/${currentCourseId}/search`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ query, top_k: 10 })
        });
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || '证据搜索失败');
        renderEvidenceSearchResult(data);
    } catch (err) {
        target.innerHTML = renderErrorState('证据搜索失败', err.message);
    } finally {
        button.innerText = originalText;
        button.disabled = false;
    }
}

function renderEvidenceSearchResult(data) {
    const target = document.getElementById('source-search-result');
    const chunksById = new Map((data.chunks || []).map(chunk => [chunk.id, chunk]));
    const vectorMeta = (data.retrieval_meta || {}).vector || {};
    const citations = (data.citations || []).map(ref => {
        const chunk = chunksById.get(ref.chunk_id) || {};
        return {
            ...ref,
            retrieval_run_id: data.retrieval_run_id,
            retrieval_score: chunk.retrieval_score,
            vector_score: chunk.vector_score,
            retrieval_sources: chunk._retrieval_sources || [],
            embedding_model: chunk.embedding_model || chunk._embedding_model || vectorMeta.model || '',
            embedding_provider: chunk.embedding_provider || chunk._embedding_provider || vectorMeta.provider || '',
            token_count: chunk.token_count
        };
    });
    target.innerHTML = `
        <div class="qa-answer-head">
            <span class="pill">关键词 ${escapeHtml((data.tokens || []).join(' / ') || data.query || '未分词')}</span>
            <span class="pill">候选 ${Number(data.candidate_count || 0)}</span>
            <span class="pill">命中 ${citations.length}</span>
            <span class="pill">${escapeHtml(data.mode || 'hybrid')}</span>
            ${vectorMeta.model ? `<span class="pill">向量 ${escapeHtml(vectorMeta.model)}</span>` : ''}
            ${data.retrieval_run_id ? `<span class="pill">检索 ${escapeHtml(String(data.retrieval_run_id).slice(0, 8))}</span>` : ''}
        </div>
        <div class="source-result-list">
            ${citations.length ? citations.map((ref, index) => `
                <button type="button" class="source-result-card" onclick="showSourceEvidenceFromEncoded('${sourcePayload(ref)}')">
                    <span class="source-result-rank">${String(index + 1).padStart(2, '0')}</span>
                    <span class="source-result-main">
                        <strong>${escapeHtml(ref.weight || 'C')}级 · ${escapeHtml(ref.material || '资料')} ${escapeHtml(sourceLocation(ref))}</strong>
                        <small>${escapeHtml(ref.section_title || ref.material_type || '课程资料')} · ${escapeHtml(citationStatusLabel(ref))}${typeof ref.retrieval_score === 'number' ? ` · score ${escapeHtml(ref.retrieval_score)}` : ''}${typeof ref.vector_score === 'number' ? ` · vector ${escapeHtml(ref.vector_score)}` : ''}</small>
                        <em>${escapeHtml(compactText(ref.snippet || ref.quote || '', 150))}</em>
                    </span>
                </button>
            `).join('') : '<p class="text-secondary">没有检索到匹配片段。换一个课程关键词，或先上传更完整的老师资料。</p>'}
        </div>
    `;
}

async function loadStudyArtifacts() {
    if (!currentCourseId) return;
    try {
        const res = await fetch(`/api/courses/${currentCourseId}/study-artifacts`);
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || '读取考试材料失败');
        renderStudyArtifacts(data);
    } catch (err) {
        document.getElementById('artifact-list').innerHTML = `<div class="glass-panel">${renderErrorState('读取考试材料失败', err.message)}</div>`;
    }
}

async function generateStudyArtifact(type, button) {
    if (!currentCourseId) return;
    const status = document.getElementById('artifact-status');
    const originalText = button.querySelector('strong')?.innerText || button.innerText;
    status.style.display = 'block';
    status.classList.remove('danger');
    status.innerHTML = renderLoadingState(`正在生成 ${originalText}`, '生成完成后会自动保存到下方列表。');
    setButtonLoading(button, true, '生成中...');
    try {
        const data = await startCourseJob('generate-study-artifact', { artifact_type: type }, { label: originalText });
        if (data.error) throw new Error(data.error || '生成失败');
        status.innerText = `已生成：${data.title}`;
        await loadStudyArtifacts();
    } catch (err) {
        status.classList.add('danger');
        status.innerHTML = renderErrorState('生成失败', err.message);
    } finally {
        setButtonLoading(button, false);
    }
}

function renderStudyArtifacts(artifacts) {
    const list = document.getElementById('artifact-list');
    if (!artifacts || !artifacts.length) {
        list.innerHTML = `
            <div class="glass-panel resource-empty">
                <h4>还没有学习产物</h4>
                <p class="text-secondary mt-4">先上传资料并生成知识地图，再生成结构化笔记、速记卡、考点自测或考点关系图。</p>
            </div>
        `;
        return;
    }
    list.innerHTML = artifacts.map(artifact => `
        <details class="artifact-card glass-panel">
            <summary>
                <span class="resource-platform">${escapeHtml(artifactLabel(artifact.artifact_type, artifact.artifact_label))}</span>
                <strong>${escapeHtml(artifact.title || '未命名产物')}</strong>
                <small>${escapeHtml(new Date(artifact.created_at).toLocaleString())}</small>
            </summary>
            ${renderArtifactBody(artifact)}
        </details>
    `).join('');
}

function artifactLabel(type, fallback) {
    const labels = {
        study_guide: '结构化笔记',
        flashcards: '速记卡',
        quiz: '考点自测',
        mind_map: '考点关系图',
        audio_script: '讲解稿（可选）'
    };
    return labels[type] || fallback || '考试材料';
}

function renderArtifactBody(artifact) {
    const type = artifact.artifact_type || '';
    const markdown = artifact.content_markdown || '';
    if (type === 'flashcards') return renderFlashcardArtifact(markdown);
    if (type === 'mind_map') return renderMindMapArtifact(markdown);
    if (type === 'quiz') return `<div class="artifact-body artifact-quiz markdown-body">${marked.parse(markdown)}</div>`;
    return `<div class="markdown-body artifact-body">${marked.parse(markdown)}</div>`;
}

function renderFlashcardArtifact(markdown) {
    const cards = [];
    let front = '';
    markdown.split('\n').forEach(line => {
        const text = line.replace(/^[-*#\s]+/, '').trim();
        if (text.startsWith('正面：') || text.startsWith('正面:')) {
            front = text.replace(/^正面[:：]\s*/, '');
        } else if ((text.startsWith('背面：') || text.startsWith('背面:')) && front) {
            cards.push({ front, back: text.replace(/^背面[:：]\s*/, '') });
            front = '';
        }
    });
    if (!cards.length) return `<div class="markdown-body artifact-body">${marked.parse(markdown)}</div>`;
    return `
        <div class="artifact-body artifact-flashcard-grid">
            ${cards.slice(0, 12).map(card => `
                <article class="artifact-flashcard">
                    <div class="artifact-flashcard-face">
                        <span>正面</span>
                        <strong>${escapeHtml(card.front)}</strong>
                    </div>
                    <div class="artifact-flashcard-face is-back">
                        <span>背面</span>
                        <p>${escapeHtml(card.back)}</p>
                    </div>
                </article>
            `).join('')}
        </div>
    `;
}

function renderMindMapArtifact(markdown) {
    const lines = markdown.split('\n')
        .map(line => line.trim())
        .filter(line => /^(#{1,3}\s+|[-*]\s+)/.test(line))
        .map(line => line.replace(/^#{1,3}\s+/, '').replace(/^[-*]\s+/, '').replace(/\*\*/g, '').trim())
        .filter(Boolean);
    const root = lines[0] || '课程考点关系图';
    const nodes = lines.slice(1, 13);
    return `
        <div class="artifact-body">
            <div class="mind-map-canvas">
                <div class="mind-map-root">${escapeHtml(root)}</div>
                <div class="mind-map-node-grid">
                    ${nodes.length ? nodes.map((node, index) => `
                        <div class="mind-map-node" style="--node-index:${index + 1}">
                            <span>${String(index + 1).padStart(2, '0')}</span>
                            <strong>${escapeHtml(compactText(node, 52))}</strong>
                        </div>
                    `).join('') : '<p class="text-secondary">没有可视化节点，先生成知识地图或补充资料。</p>'}
                </div>
            </div>
            <details class="mind-map-raw">
                <summary>查看原始大纲</summary>
                <div class="markdown-body">${marked.parse(markdown)}</div>
            </details>
        </div>
    `;
}

function renderLLMSettings(settings) {
    if (!settings) return;
    document.getElementById('st-provider').value = settings.provider || 'dashscope';
    document.getElementById('st-base-url').value = settings.base_url || '';
    document.getElementById('st-model').value = settings.model || '';
    document.getElementById('st-embedding-model').value = settings.embedding_model || '';
    document.getElementById('st-api-key').value = '';
    document.getElementById('st-api-key').placeholder = settings.api_key_set
        ? `当前运行已配置：${settings.api_key_preview}`
        : 'sk-... / 百炼 API Key';
    const sourceLabel = settings.api_key_source === 'environment' ? '环境变量' : '本次运行';
    document.getElementById('st-key-status').innerText = settings.api_key_set
        ? `当前 API Key 来自${sourceLabel}：${settings.api_key_preview}。不会写入本地文件。`
        : '未配置 API Key。不会写入本地文件；留空保存时不会覆盖当前运行中的 Key。';
    document.getElementById('st-enable-thinking').checked = Boolean(settings.enable_thinking);
    document.getElementById('st-timeout').value = settings.timeout || 120;
    document.getElementById('st-online-timeout').value = settings.online_source_timeout || 25;
    document.getElementById('st-per-source-limit').value = settings.per_source_limit || 10;
}

function currentLLMPreset() {
    const provider = document.getElementById('st-provider').value || 'dashscope';
    const presets = (llmSettings && llmSettings.provider_presets) || DEFAULT_LLM_PRESETS;
    return presets[provider] || DEFAULT_LLM_PRESETS.custom;
}

function applyProviderPreset(force = false) {
    const preset = currentLLMPreset();
    const baseUrl = document.getElementById('st-base-url');
    const model = document.getElementById('st-model');
    if (force || !baseUrl.value.trim()) baseUrl.value = preset.base_url || '';
    if (force || !model.value.trim()) model.value = preset.model || '';
}

function collectLLMSettingsForm() {
    const apiKey = document.getElementById('st-api-key').value.trim();
    const data = {
        provider: document.getElementById('st-provider').value,
        base_url: document.getElementById('st-base-url').value.trim(),
        model: document.getElementById('st-model').value.trim(),
        embedding_model: document.getElementById('st-embedding-model').value.trim(),
        enable_thinking: document.getElementById('st-enable-thinking').checked,
        timeout: Number(document.getElementById('st-timeout').value || 120),
        online_source_timeout: Number(document.getElementById('st-online-timeout').value || 25),
        per_source_limit: Number(document.getElementById('st-per-source-limit').value || 10)
    };
    if (apiKey) data.api_key = apiKey;
    return data;
}

function showSettingsStatus(message, type = 'success') {
    const box = document.getElementById('settings-status');
    if (!box) return;
    box.style.display = 'block';
    box.classList.toggle('danger', type === 'danger');
    box.innerText = message;
}

// Setup Forms
function setupForms() {
    // Open Modals
    document.getElementById('btn-new-course').addEventListener('click', () => {
        document.getElementById('modal-new-course').classList.add('active');
    });
    document.getElementById('btn-delete-course').addEventListener('click', deleteCurrentCourse);
    document.getElementById('btn-settings').addEventListener('click', () => {
        loadLLMSettings();
        document.getElementById('modal-settings').classList.add('active');
    });

    document.querySelectorAll('.prompt-chip').forEach(chip => {
        chip.addEventListener('click', () => {
            document.getElementById('qa-question').value = chip.dataset.prompt || chip.innerText;
            document.getElementById('qa-question').focus();
        });
    });
    document.getElementById('btn-ask-source').addEventListener('click', askCourseSources);
    document.getElementById('btn-search-source').addEventListener('click', searchCourseEvidence);
    document.getElementById('btn-print-map').addEventListener('click', () => window.print());
    document.getElementById('btn-print-open-book').addEventListener('click', () => window.print());
    document.getElementById('source-search-query').addEventListener('keydown', event => {
        if (event.key === 'Enter') {
            event.preventDefault();
            searchCourseEvidence();
        }
    });
    document.querySelectorAll('.studio-card').forEach(card => {
        card.addEventListener('click', () => generateStudyArtifact(card.dataset.artifactType, card));
    });
    document.getElementById('btn-refresh-loop').addEventListener('click', loadLearningLoop);
    document.getElementById('btn-job-close').addEventListener('click', () => {
        document.getElementById('job-tray').classList.remove('active');
    });
    document.getElementById('btn-job-retry').addEventListener('click', async () => {
        if (!lastJobRequest) return;
        try {
            await startCourseJob(lastJobRequest.action, lastJobRequest.payload, lastJobRequest.options);
        } catch (err) {
            showJobTray({
                label: lastJobRequest.options?.label || '后台任务',
                message: err.message,
                progress: 100,
                status: 'failed'
            });
        }
    });

    document.getElementById('st-provider').addEventListener('change', () => {
        applyProviderPreset(true);
    });

    // Save Settings
    document.getElementById('form-settings').addEventListener('submit', async (e) => {
        e.preventDefault();
        const data = collectLLMSettingsForm();
        const btn = e.target.querySelector('button[type="submit"]');
        const originalText = btn.innerText;
        btn.innerText = '保存中...';
        btn.disabled = true;
        try {
            const res = await fetch('/api/settings', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(data)
            });
            const json = await res.json();
            if (!res.ok || json.error) throw new Error(json.error || '保存失败');
            llmSettings = json.settings;
            renderLLMSettings(llmSettings);
            showSettingsStatus(`已在当前运行中生效：${llmSettings.provider} · ${llmSettings.model}。API Key 未写入本地文件。`, 'success');
        } catch (err) {
            showSettingsStatus(`保存失败：${err.message}`, 'danger');
        } finally {
            btn.innerText = originalText;
            btn.disabled = false;
        }
    });

    document.getElementById('btn-test-llm').addEventListener('click', async (e) => {
        const btn = e.currentTarget;
        const originalText = btn.innerText;
        btn.innerText = '测试中...';
        btn.disabled = true;
        try {
            await fetch('/api/settings', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(collectLLMSettingsForm())
            });
            const res = await fetch('/api/settings/test', { method: 'POST' });
            const json = await res.json();
            if (!res.ok || !json.ok) {
                throw new Error(json.message || '连接失败');
            }
            showSettingsStatus(`连接成功：${json.model} 返回「${json.message}」`, 'success');
            await loadLLMSettings();
        } catch (err) {
            showSettingsStatus(`连接失败：${err.message}`, 'danger');
        } finally {
            btn.innerText = originalText;
            btn.disabled = false;
        }
    });

    // New Course
    document.getElementById('form-new-course').addEventListener('submit', async (e) => {
        e.preventDefault();
        const data = {
            name: document.getElementById('nc-name').value,
            university: document.getElementById('nc-uni').value,
            exam_type: document.getElementById('nc-exam-type').value,
            target_score: document.getElementById('nc-target-score').value,
            remaining_time: document.getElementById('nc-remaining-time').value,
            student_level: document.getElementById('nc-student-level').value,
            exam_date: document.getElementById('nc-exam-date').value
        };
        const res = await fetch('/api/courses', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(data)
        });
        const json = await res.json();
        document.getElementById('modal-new-course').classList.remove('active');
        await loadCourses();
        document.getElementById('course-selector').value = json.id;
        document.getElementById('course-selector').dispatchEvent(new Event('change'));
    });

    // Upload Material
    document.getElementById('upload-form').addEventListener('submit', async (e) => {
        e.preventDefault();
        if (!currentCourseId) return;

        const fileInput = document.getElementById('file-input');
        if (!fileInput.files[0]) return;

        const formData = new FormData();
        formData.append('file', fileInput.files[0]);

        const btn = e.target.querySelector('button');
        const list = document.getElementById('materials-list');
        setButtonLoading(btn, true, '解析中...');
        list.innerHTML = renderLoadingState('正在解析资料', '正在抽取页码、片段和本地检索索引。');
        try {
            const res = await fetch(`/api/courses/${currentCourseId}/materials/upload`, {
                method: 'POST',
                body: formData
            });
            const result = await res.json();
            if (!res.ok || result.error) throw new Error(result.error || '上传解析失败');
            fileInput.value = '';
            await loadMaterials();
        } catch (err) {
            list.innerHTML = renderErrorState('上传解析失败', err.message);
        } finally {
            setButtonLoading(btn, false);
        }
    });

    // Action Buttons
    document.getElementById('btn-generate-map').addEventListener('click', async (e) => {
        const button = e.currentTarget;
        setButtonLoading(button, true, '生成中...');
        document.getElementById('concept-graph-panel').innerHTML = renderLoadingState('正在生成知识地图', '正在更新课程画像、抽取考点并同步概念关系。');
        document.getElementById('knowledge-map-list').innerHTML = renderLoadingState('等待考点结构', '后台任务完成后会自动刷新。');
        try {
            await startCourseJob('generate-knowledge-map', {}, { label: '知识地图' });
            await loadKnowledgeMap();
            loadDashboard();
        } catch (err) {
            document.getElementById('concept-graph-panel').innerHTML = renderErrorState('知识地图生成失败', err.message);
            document.getElementById('knowledge-map-list').innerHTML = '';
        } finally {
            setButtonLoading(button, false);
        }
    });

    document.getElementById('btn-generate-plan').addEventListener('click', async (e) => {
        const button = e.currentTarget;
        setButtonLoading(button, true, '排程中...');
        const div = document.getElementById('plan-result');
        div.style.display = 'block';
        div.innerHTML = renderLoadingState('正在生成突击计划', '正在把目标分数、剩余时间和当前基础拆成行动清单。');
        const req = {
            time_left: document.getElementById('plan-time').value,
            target_score: document.getElementById('plan-score').value,
            current_level: document.getElementById('plan-level').value
        };
        try {
            const data = await startCourseJob('generate-study-plan', req, { label: '突击计划' });
            div.innerHTML = marked.parse(data.plan?.plan_markdown || data.plan || '');
        } catch (err) {
            div.innerHTML = renderErrorState('突击计划生成失败', err.message);
        } finally {
            setButtonLoading(button, false);
        }
    });

    document.getElementById('btn-generate-questions').addEventListener('click', async (e) => {
        const button = e.currentTarget;
        setButtonLoading(button, true, '构建中...');
        document.getElementById('practice-empty').innerHTML = renderLoadingState('正在生成题库', '正在按知识地图和资料证据生成可判分题目。');
        document.getElementById('practice-empty').style.display = 'block';
        try {
            await startCourseJob('generate-questions', {}, { label: '题库生成' });
            await loadPracticeEngine();
        } catch (err) {
            document.getElementById('practice-empty').innerHTML = renderErrorState('题库生成失败', err.message);
        } finally {
            setButtonLoading(button, false, '重新生成题库');
        }
    });

    document.getElementById('btn-discover-resources').addEventListener('click', async (e) => {
        const button = e.currentTarget;
        setButtonLoading(button, true, '研究中...');
        document.getElementById('research-brief').innerHTML = renderLoadingState('正在在线研究', '正在检索并筛选外部资料，网络慢时可能需要几十秒。');
        document.getElementById('resources-list').innerHTML = '';
        try {
            await startCourseJob('discover-resources', {}, { label: '在线研究' });
            await loadResources();
        } catch (err) {
            document.getElementById('research-brief').innerHTML = '';
            document.getElementById('resources-list').innerHTML = `<div class="glass-panel">${renderErrorState('在线研究失败', err.message)}</div>`;
        } finally {
            setButtonLoading(button, false, '重新研究');
        }
    });

    document.getElementById('btn-generate-strategy').addEventListener('click', async (e) => {
        const button = e.currentTarget;
        setButtonLoading(button, true, '生成中...');
        const target = document.getElementById('strategy-result');
        target.innerHTML = renderLoadingState('正在生成考试策略', '正在判断资料可信度、题型结构和冲分阶梯。');
        try {
            const data = await startCourseJob('generate-exam-strategy', {}, { label: '考试策略' });
            target.innerHTML = renderExamStrategy(data);
        } catch (err) {
            target.innerHTML = renderErrorState('考试策略生成失败', err.message);
        } finally {
            setButtonLoading(button, false, '生成策略');
        }
    });

    document.getElementById('btn-generate-open-book').addEventListener('click', async (e) => {
        const button = e.currentTarget;
        setButtonLoading(button, true, '生成中...');
        const target = document.getElementById('open-book-result');
        target.innerHTML = renderLoadingState('正在生成开卷索引', '正在整理考点关键词、页码、定位时间和可能问法。');
        try {
            const data = await startCourseJob('generate-open-book-index', {}, { label: '开卷索引' });
            target.innerHTML = renderOpenBookIndex(data);
        } catch (err) {
            target.innerHTML = renderErrorState('开卷索引生成失败', err.message);
        } finally {
            setButtonLoading(button, false, '生成索引');
        }
    });

    document.getElementById('btn-generate-pack').addEventListener('click', async (e) => {
        const button = e.currentTarget;
        setButtonLoading(button, true, '提炼中...');
        const div = document.getElementById('pack-result');
        div.style.display = 'block';
        div.innerHTML = renderLoadingState('正在提炼考前抢救包', '正在收拢策略、考点、错题、开卷索引和补课建议。');
        try {
            const data = await startCourseJob('generate-exam-pack', {}, { label: '考前包' });
            const markdown = data.markdown || data.pack_markdown || data.content_markdown || '';
            if (document.body.classList.contains('panic-mode')) {
                div.innerHTML = `<div class="panic-card p-4"><h3>极速突击精华</h3>${marked.parse(markdown)}</div>`;
            } else {
                div.innerHTML = marked.parse(markdown);
            }
        } catch (err) {
            div.innerHTML = renderErrorState('考前包生成失败', err.message);
        } finally {
            setButtonLoading(button, false, '一键提炼打印版');
        }
    });

    document.getElementById('btn-export-markdown').addEventListener('click', () => {
        if (!currentCourseId) return;
        window.open(`/api/courses/${currentCourseId}/export-markdown`, '_blank');
    });

    document.getElementById('btn-copy-share').addEventListener('click', async (e) => {
        if (!currentCourseId) return;
        const originalText = e.target.innerText;
        e.target.innerText = '复制中...';
        try {
            const res = await fetch(`/api/courses/${currentCourseId}/share-summary`);
            const data = await res.json();
            if (!res.ok || data.error) throw new Error(data.error || '生成分享摘要失败');
            await navigator.clipboard.writeText(data.share_text || '');
            e.target.innerText = '已复制';
        } catch (err) {
            alert(`复制失败：${err.message}`);
            e.target.innerText = originalText;
        }
        setTimeout(() => {
            e.target.innerText = originalText;
        }, 1600);
    });

    // Flashcard Setup
    const fc = document.getElementById('flashcard');
    fc.addEventListener('click', (e) => {
        // Prevent flip if clicking actions or inputs
        if (e.target.tagName === 'BUTTON' || e.target.tagName === 'TEXTAREA') return;
        fc.classList.toggle('is-flipped');
        if (fc.classList.contains('is-flipped')) {
            document.getElementById('fc-actions').classList.add('visible');
            document.getElementById('fc-teach-back-section').style.display = 'block';
        }
    });

    // Teach back submission
    document.getElementById('btn-submit-tb').addEventListener('click', async (e) => {
        const q = currentQuestions[currentFlashcardIndex];
        const ans = document.getElementById('tb-user-answer').value;
        if (!ans.trim() || !q) return;

        const button = e.currentTarget;
        const resDiv = document.getElementById('tb-result');
        setButtonLoading(button, true, '判分中...');
        resDiv.innerHTML = renderLoadingState('正在判分', '正在按参考答案和采分点评估你的答案。');
        try {
            const res = await fetch(`/api/questions/${q.id}/submit-answer`, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({answer: ans})
            });
            const data = await res.json();
            if (!res.ok || data.error) throw new Error(data.error || '判分失败');
            const isGood = data.score >= 7.0;
            resDiv.innerHTML = `
                <div class="feedback-bubble ${isGood ? '' : 'danger'}">
                    <div style="font-weight:700;font-size:1.2rem;">得分: ${data.score} / 10</div>
                    <p class="mt-4">${escapeHtml(data.feedback || '')}</p>
                    ${data.missing_points && data.missing_points.length > 0 ? `<p class="mt-4" style="color:var(--danger)">缺失采分点: ${data.missing_points.map(escapeHtml).join(', ')}</p>` : ''}
                </div>
            `;
            document.getElementById('flashcard').classList.add('is-flipped');
            document.getElementById('fc-actions').classList.add('visible');
        } catch (err) {
            resDiv.innerHTML = renderErrorState('判分失败', err.message);
        } finally {
            setButtonLoading(button, false, '重新提交');
        }
    });
}

async function deleteCurrentCourse() {
    const course = getCurrentCourse();
    if (!course) return;
    const confirmed = window.confirm(`确定删除课程“${course.name}”吗？\n\n课程资料、知识地图、题库、错题、资源研究、考前包和后台任务记录都会永久删除。`);
    if (!confirmed) return;

    const button = document.getElementById('btn-delete-course');
    const originalText = button.innerText;
    button.innerText = '删除中...';
    button.disabled = true;
    try {
        const res = await fetch(`/api/courses/${course.id}`, { method: 'DELETE' });
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || '删除失败');
        currentCourseId = null;
        lastJobRequest = null;
        document.getElementById('job-tray').classList.remove('active');
        await loadCourses();
        syncCourseSelectors('');
        switchView('home');
    } catch (err) {
        alert(`课程删除失败：${err.message}`);
    } finally {
        button.innerText = originalText;
        button.disabled = false;
    }
}

// Data Loaders
async function loadCourses() {
    const res = await fetch('/api/courses');
    const courses = await res.json();
    if (!res.ok || courses.error) throw new Error(courses.error || '读取课程失败');
    coursesById = new Map(courses.map(course => [course.id, course]));
    const selector = document.getElementById('course-selector');
    const homeSelector = document.getElementById('home-course-selector');
    populateCourseSelect(selector, courses, '-- 返回起始页 --');
    populateCourseSelect(homeSelector, courses, '选择已有课程');
    syncCourseSelectors(currentCourseId);
    if (!currentCourseId) setShellMode('home');
}

function populateCourseSelect(selector, courses, placeholder) {
    selector.innerHTML = `<option value="">${placeholder}</option>`;
    courses.forEach(c => {
        const opt = document.createElement('option');
        opt.value = c.id;
        opt.innerText = c.name;
        selector.appendChild(opt);
    });
}

async function loadDashboard() {
    let data;
    try {
        const res = await fetch(`/api/courses/${currentCourseId}/dashboard`);
        data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || '读取指挥中心失败');
    } catch (err) {
        document.getElementById('war-room-panel').innerHTML = `<div class="glass-panel compact-panel">${renderErrorState('指挥中心读取失败', err.message)}</div>`;
        return;
    }
    
    document.getElementById('dash-course-name').innerText = data.course_name;
    document.getElementById('dash-countdown').innerText = formatCountdown(data.days_until_exam);
    document.getElementById('dash-today-answered').innerText = data.today_answered;
    document.getElementById('dash-mastery').innerText = `${data.mastery_percent}%`;
    document.getElementById('dash-weak-priority').innerText = data.weak_priority_count ?? 0;
    document.getElementById('dash-estimated-score').innerText = data.estimated_score ?? '--';
    refreshCramMode(data);
    renderWarRoom(data.war_room || {});
    renderCramWindows((data.war_room || {}).cram_windows || []);
    renderEvidenceHub((data.war_room || {}).source_evidence || []);
    loadAdaptivePanel();

    const tasksDiv = document.getElementById('dash-tasks');
    if (data.tasks.length === 0) {
        tasksDiv.innerHTML = '<p class="text-secondary">休息一下，今天没有紧急任务。</p>';
    } else {
        tasksDiv.innerHTML = data.tasks.map(t => `
            <div class="task-item">
                <div>
                    <span style="font-size:1.2rem;">${t.title}</span>
                </div>
                <button class="btn btn-primary" onclick="handleTask('${t.type}')">${t.action}</button>
            </div>
        `).join('');
    }

    loadStreakHeatmap();
}

async function fetchLearningLoop() {
    if (!currentCourseId) return null;
    const res = await fetch(`/api/courses/${currentCourseId}/learning-loop`);
    const data = await res.json();
    if (!res.ok || data.error) throw new Error(data.error || '读取自适应复习失败');
    return data;
}

async function loadAdaptivePanel() {
    const panel = document.getElementById('adaptive-panel');
    if (!panel || !currentCourseId) return;
    try {
        const data = await fetchLearningLoop();
        renderAdaptivePanel(data);
    } catch (err) {
        panel.innerHTML = `<div class="glass-panel compact-panel">${renderErrorState('今日复习队列读取失败', err.message)}</div>`;
    }
}

function renderAdaptivePanel(data) {
    const panel = document.getElementById('adaptive-panel');
    const stats = data.review_stats || {};
    const forecast = data.mastery_forecast || {};
    const weakTopics = data.weak_topics || [];
    panel.innerHTML = `
        <section class="glass-panel compact-panel adaptive-summary-card">
            <div class="adaptive-summary-main">
                <div>
                    <span class="war-room-label">${modeLabel(data.mode)}</span>
                    <h3>${escapeHtml(data.today_goal || '今日复习队列已生成')}</h3>
                </div>
                <button class="btn btn-primary" onclick="handleTask('learning-loop')">进入复习</button>
            </div>
            <div class="adaptive-metrics">
                <div><strong>${stats.due || 0}</strong><span>到期</span></div>
                <div><strong>${weakTopics.length}</strong><span>薄弱点</span></div>
                <div><strong>${forecast.after_today ?? forecast.current ?? 0}%</strong><span>今日后预估</span></div>
            </div>
            <div class="adaptive-weak-strip">
                ${weakTopics.length ? weakTopics.slice(0, 4).map(topic => `<span class="pill">${escapeHtml(topic.importance || 'B')} · ${escapeHtml(compactText(topic.name, 12))}</span>`).join('') : '<span class="pill">暂无高优先级薄弱点</span>'}
            </div>
        </section>
    `;
}

async function loadLearningLoop() {
    const root = document.getElementById('learning-loop-root');
    if (!root || !currentCourseId) return;
    root.innerHTML = `<div class="glass-panel compact-panel">${renderLoadingState('正在刷新今日复习队列', '正在计算到期复习、薄弱点和诊断抽查。')}</div>`;
    try {
        const data = await fetchLearningLoop();
        renderLearningLoop(data);
    } catch (err) {
        root.innerHTML = `<div class="glass-panel compact-panel">${renderErrorState('读取失败', err.message)}</div>`;
    }
}

function renderLearningLoop(data) {
    const root = document.getElementById('learning-loop-root');
    const stats = data.review_stats || {};
    const dueItems = data.due_items || [];
    const weakTopics = data.weak_topics || [];
    const diagnostic = data.diagnostic || [];
    const protocol = data.protocol || [];
    const forecast = data.mastery_forecast || {};
    root.innerHTML = `
        <section class="learning-hero glass-panel">
            <div>
                <span class="war-room-label">${modeLabel(data.mode)}</span>
                <h2>${escapeHtml(data.today_goal || '今日闭环')}</h2>
                <p class="text-secondary mt-4">${formatHoursLeft(data.hours_left)} · 到期 ${stats.due || 0} 项 · 已掌握 ${stats.mastered || 0} 项</p>
            </div>
            <div class="mastery-ring">
                <strong>${forecast.current ?? 0}%</strong>
                <span>当前掌握</span>
            </div>
        </section>

        <section class="adaptive-grid">
            <div class="glass-panel compact-panel">
                <h4>今日节奏</h4>
                <div class="protocol-list">
                    ${protocol.map(item => `
                        <article class="protocol-item">
                            <span>${escapeHtml(item.label)}</span>
                            <div>
                                <strong>${escapeHtml(item.title)}</strong>
                                <p>${escapeHtml(item.detail)}</p>
                            </div>
                        </article>
                    `).join('') || '<p class="text-secondary">暂无节奏建议。</p>'}
                </div>
            </div>

            <div class="glass-panel compact-panel">
                <h4>薄弱点雷达</h4>
                <div class="weak-topic-list">
                    ${weakTopics.length ? weakTopics.map(topic => `
                        <article class="weak-topic">
                            <div>
                                <strong>${escapeHtml(topic.name)}</strong>
                                <small>${escapeHtml(topic.reason || '')}</small>
                            </div>
                            <span>${Number(topic.mastery_score || 0).toFixed(1)} / 5</span>
                        </article>
                    `).join('') : '<p class="text-secondary">暂无高优先级薄弱点。</p>'}
                </div>
            </div>
        </section>

        <section class="glass-panel compact-panel">
            <div class="index-toolbar">
                <h3>到期复习队列</h3>
                <span class="pill">${stats.total || 0} 项总队列</span>
            </div>
            <div class="review-queue">
                ${dueItems.length ? dueItems.map(renderReviewItem).join('') : `
                    <div class="empty-state">
                        <strong>当前没有到期项</strong>
                        <p class="text-secondary">可以去生成题库、学习产物，或抽查下方诊断题。</p>
                    </div>
                `}
            </div>
        </section>

        <section class="glass-panel compact-panel">
            <div class="index-toolbar">
                <h3>诊断抽查</h3>
                <button class="btn btn-secondary" onclick="handleTask('practice')">生成题库</button>
            </div>
            <div class="diagnostic-grid">
                ${diagnostic.length ? diagnostic.map(renderDiagnosticCard).join('') : '<p class="text-secondary">先生成知识地图或题库。</p>'}
            </div>
        </section>

        <section class="glass-panel compact-panel">
            <h4>下一步</h4>
            <div class="next-action-grid">
                ${(data.next_actions || []).map(action => `
                    <button class="task-button" onclick="handleTask('${escapeHtml(action.type)}')">${escapeHtml(action.title)}</button>
                `).join('') || '<p class="text-secondary">当前不需要额外操作。</p>'}
            </div>
        </section>
    `;
}

function renderReviewItem(item) {
    const refs = item.source_refs || [];
    return `
        <article class="review-item">
            <div class="review-item-head">
                <div>
                    <span class="resource-platform">${escapeHtml(reviewTypeLabel(item.item_type))}</span>
                    <h4>${escapeHtml(item.title || '复习项')}</h4>
                </div>
                <div class="review-priority">${Number(item.priority || 0).toFixed(1)}</div>
            </div>
            <p class="review-prompt">${escapeHtml(item.prompt || '')}</p>
            ${refs.length ? `<div>${renderSourceRefs(refs, item.title)}</div>` : ''}
            <details class="review-answer">
                <summary>查看参考答案</summary>
                <div>${escapeHtml(item.answer || '暂无参考答案。').replace(/\n/g, '<br>')}</div>
            </details>
            <div class="review-actions">
                <button type="button" class="btn btn-danger" aria-pressed="false" onclick="submitReviewItem('${escapeHtml(item.id)}', 1, this)">不会</button>
                <button type="button" class="btn btn-secondary" aria-pressed="false" onclick="submitReviewItem('${escapeHtml(item.id)}', 3, this)">模糊</button>
                <button type="button" class="btn btn-success" aria-pressed="false" onclick="submitReviewItem('${escapeHtml(item.id)}', 5, this)">掌握</button>
            </div>
            <small class="text-secondary">上次安排：${escapeHtml(formatDueAt(item.due_at))}</small>
        </article>
    `;
}

function renderDiagnosticCard(item) {
    return `
        <details class="diagnostic-card">
            <summary>
                <span class="importance-badge">${escapeHtml(item.importance || 'B')}</span>
                <strong>${escapeHtml(item.topic || '诊断题')}</strong>
            </summary>
            <p>${escapeHtml(item.prompt || '')}</p>
            <div class="diagnostic-answer">${escapeHtml(item.expected || '暂无参考答案。')}</div>
            ${item.source_refs && item.source_refs.length ? `<div>${renderSourceRefs(item.source_refs, item.topic)}</div>` : ''}
        </details>
    `;
}

async function loadKnowledgeMap() {
    const graphPanel = document.getElementById('concept-graph-panel');
    const list = document.getElementById('knowledge-map-list');
    if (!graphPanel || !list || !currentCourseId) return;

    graphPanel.innerHTML = `<div class="glass-panel compact-panel">${renderLoadingState('正在读取概念图谱', '正在同步概念节点、关系和证据覆盖。')}</div>`;
    list.innerHTML = `<div class="glass-panel compact-panel">${renderLoadingState('正在读取考点列表', '正在加载核心知识点和来源证据。')}</div>`;

    const [topicsResult, graphResult] = await Promise.allSettled([
        fetchJson(`/api/courses/${currentCourseId}/knowledge-map`, '读取知识地图失败'),
        fetchJson(`/api/courses/${currentCourseId}/concept-graph`, '读取概念图谱失败')
    ]);

    if (topicsResult.status === 'fulfilled') {
        renderKnowledgeMapTopics(topicsResult.value || []);
    } else {
        list.innerHTML = `<div class="glass-panel compact-panel">${renderErrorState('知识地图读取失败', topicsResult.reason.message)}</div>`;
    }

    if (graphResult.status === 'fulfilled') {
        renderConceptGraph(graphResult.value || {});
    } else {
        graphPanel.innerHTML = `<div class="glass-panel compact-panel">${renderErrorState('概念图谱读取失败', graphResult.reason.message)}</div>`;
    }
}

async function fetchJson(url, fallbackMessage) {
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.error) throw new Error(data.error || fallbackMessage);
    return data;
}

function renderKnowledgeMapTopics(topics) {
    const list = document.getElementById('knowledge-map-list');
    if (!list) return;
    if (!topics.length) {
        list.innerHTML = `
            <div class="glass-panel compact-panel empty-state">
                <strong>还没有考点结构</strong>
                <p class="text-secondary">先上传课程资料，再点击“提取核心知识点”。</p>
            </div>
        `;
        return;
    }
    list.innerHTML = topics.map(topic => `
        <article class="glass-panel topic-map-card">
            <div class="topic-map-head">
                <span class="importance-badge">${escapeHtml(topic.importance || 'B')}</span>
                <div>
                    <h4>${escapeHtml(topic.name || '未命名考点')}</h4>
                    <small>${escapeHtml(topic.category || '核心考点')} · 掌握 ${Number(topic.mastery_score || 0).toFixed(1)} / 5</small>
                </div>
            </div>
            <p>${escapeHtml(compactText(topic.summary || topic.exam_answer_short || '暂无摘要。', 130))}</p>
            <div class="topic-map-meta">
                ${renderMiniList('题型', topic.possible_question_types || [])}
                ${renderMiniList('易错', topic.common_mistakes || [])}
            </div>
            ${topic.exam_answer_short ? `<div class="topic-answer-short">${escapeHtml(topic.exam_answer_short)}</div>` : ''}
            <div>${renderSourceRefs(topic.source_refs || [], topic.name)}</div>
        </article>
    `).join('');
}

function renderConceptGraph(graph) {
    const panel = document.getElementById('concept-graph-panel');
    if (!panel) return;
    const nodes = graph.nodes || [];
    const relations = graph.relations || [];
    const weakNodes = graph.weak_nodes || [];
    const summary = graph.summary || {};
    const actions = graph.next_actions || [];

    if (!nodes.length) {
        panel.innerHTML = `
            <section class="glass-panel compact-panel concept-empty">
                <div>
                    <h4>概念图谱</h4>
                    <p class="text-secondary">生成知识地图后，系统会把考点转成可追踪的概念节点、证据覆盖和概念关系。</p>
                </div>
                <button class="btn btn-secondary" onclick="handleTask('knowledge-map')">生成知识地图</button>
            </section>
        `;
        return;
    }

    panel.innerHTML = `
        <section class="glass-panel compact-panel concept-overview">
            <div class="index-toolbar">
                <div>
                    <h3>概念图谱</h3>
                    <p class="text-secondary">从考点、证据和关系判断复习顺序。</p>
                </div>
                <button class="btn btn-secondary" onclick="refreshConceptGraphOnly(this)">重建概念关系</button>
            </div>
            <div class="concept-summary-grid">
                ${renderConceptMetric('概念节点', summary.node_count ?? nodes.length)}
                ${renderConceptMetric('关系边', summary.relation_count ?? relations.length)}
                ${renderConceptMetric('平均覆盖', formatPercent(summary.avg_coverage))}
                ${renderConceptMetric('薄弱节点', summary.weak_count ?? weakNodes.length)}
            </div>
            <div class="concept-action-row">
                ${actions.map(action => `
                    <button class="task-button" onclick="handleTask('${escapeHtml(action.type)}')">${escapeHtml(action.title)}</button>
                `).join('') || '<span class="text-secondary">暂无额外动作。</span>'}
            </div>
        </section>

        <section class="concept-graph-grid">
            <div class="glass-panel compact-panel">
                <h4>薄弱优先</h4>
                <div class="weak-concept-list">
                    ${weakNodes.length ? weakNodes.map(renderWeakConcept).join('') : '<p class="text-secondary">当前没有明显低覆盖或低掌握节点。</p>'}
                </div>
            </div>
            <div class="glass-panel compact-panel">
                <h4>高权重关系</h4>
                <div class="concept-relation-list">
                    ${relations.length ? relations.slice(0, 8).map(renderConceptRelation).join('') : '<p class="text-secondary">暂未发现强关系；补充更多资料或生成更完整的知识地图后会更稳定。</p>'}
                </div>
            </div>
        </section>

        <section class="concept-node-grid">
            ${nodes.map(renderConceptNode).join('')}
        </section>
    `;
}

function renderConceptMetric(label, value) {
    return `
        <div class="concept-metric">
            <strong>${escapeHtml(value)}</strong>
            <span>${escapeHtml(label)}</span>
        </div>
    `;
}

function renderWeakConcept(node) {
    return `
        <article class="weak-concept-row">
            <span class="importance-badge">${escapeHtml(node.importance || 'B')}</span>
            <div>
                <strong>${escapeHtml(node.name || '未命名概念')}</strong>
                <small>${coverageLabel(node.coverage_level || node.confidence)} · 覆盖 ${formatPercent(node.coverage_score)} · 掌握 ${Number(node.mastery_score || 0).toFixed(1)} / 5</small>
            </div>
        </article>
    `;
}

function renderConceptRelation(relation) {
    return `
        <article class="concept-relation-row">
            <div>
                <strong>${escapeHtml(relation.source_name || '概念')}</strong>
                <span>${escapeHtml(relationLabel(relation.relation_type))}</span>
                <strong>${escapeHtml(relation.target_name || '概念')}</strong>
            </div>
            <small>强度 ${formatPercent(relation.weight)}</small>
        </article>
    `;
}

function renderConceptNode(node) {
    const metadata = node.metadata || {};
    const refs = (node.evidence || []).map(item => conceptEvidenceToSourceRef(item, node));
    return `
        <article class="glass-panel concept-node-card">
            <div class="concept-node-head">
                <span class="importance-badge">${escapeHtml(node.importance || 'B')}</span>
                <div>
                    <h4>${escapeHtml(node.name || '未命名概念')}</h4>
                    <small>${escapeHtml(node.category || '核心考点')} · ${coverageLabel(node.coverage_level || node.confidence)}</small>
                </div>
                <span class="coverage-badge ${coverageClass(node.coverage_level || node.confidence)}">${formatPercent(node.coverage_score)}</span>
            </div>
            <p>${escapeHtml(compactText(metadata.summary || metadata.exam_answer_short || '暂无摘要。', 130))}</p>
            <div class="concept-node-stats">
                <span>证据 ${Number(node.evidence_count || refs.length || 0)}</span>
                <span>掌握 ${Number(node.mastery_score || 0).toFixed(1)} / 5</span>
                <span>${escapeHtml((metadata.possible_question_types || []).slice(0, 2).join(' / ') || '题型待定')}</span>
            </div>
            <div class="concept-node-evidence">${renderSourceRefs(refs, node.name)}</div>
            <div class="concept-node-actions">
                ${(node.next_actions || []).map(action => `
                    <button class="task-button" onclick="handleTask('${escapeHtml(action.type)}')">${escapeHtml(action.title)}</button>
                `).join('')}
            </div>
        </article>
    `;
}

function conceptEvidenceToSourceRef(item, node) {
    return {
        topic: node.name || '',
        importance: node.importance || '',
        citation_id: item.id || '',
        chunk_id: item.chunk_id || '',
        material_id: item.material_id || '',
        material: item.material || '资料',
        page: item.page_number || 1,
        page_number: item.page_number || 1,
        weight: item.weight_level || 'C',
        snippet: item.quote || '',
        quote: item.quote || '',
        verifier_status: item.verifier_status || '',
        confidence: item.coverage_score ?? ''
    };
}

function renderMiniList(label, list) {
    const values = (list || []).filter(Boolean).slice(0, 3);
    if (!values.length) return '';
    return `
        <div class="topic-mini-list">
            <span>${escapeHtml(label)}</span>
            <strong>${values.map(item => escapeHtml(item)).join(' / ')}</strong>
        </div>
    `;
}

function formatPercent(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return '0%';
    return `${Math.round(Math.max(0, Math.min(1, number)) * 100)}%`;
}

function coverageLabel(level) {
    if (level === 'strong') return '证据强覆盖';
    if (level === 'medium') return '证据中覆盖';
    if (level === 'weak') return '证据弱覆盖';
    if (level === 'missing') return '缺证据';
    return '覆盖待定';
}

function coverageClass(level) {
    if (level === 'strong') return 'is-strong';
    if (level === 'medium') return 'is-medium';
    if (level === 'weak') return 'is-weak';
    if (level === 'missing') return 'is-missing';
    return '';
}

function relationLabel(type) {
    if (type === 'supports') return '支撑';
    if (type === 'depends_on') return '依赖';
    if (type === 'co_evidence') return '同证据';
    return '相关';
}

window.refreshConceptGraphOnly = async function(button) {
    if (!currentCourseId) return;
    const originalText = button ? button.innerText : '';
    if (button) {
        button.disabled = true;
        button.innerText = '重建中...';
    }
    try {
        await startCourseJob('generate-concept-graph', {}, { label: '概念图谱' });
        await loadKnowledgeMap();
    } catch (err) {
        document.getElementById('concept-graph-panel').innerHTML = renderErrorState('概念图谱重建失败', err.message);
    } finally {
        if (button) {
            button.disabled = false;
            button.innerText = originalText;
        }
    }
}

window.submitReviewItem = async function(itemId, score, button) {
    if (!itemId || pendingReviewSubmissions.has(itemId)) return;
    const actions = button.closest('.review-actions');
    if (!actions || actions.dataset.submitting === 'true') return;
    const buttons = Array.from(actions.querySelectorAll('button'));
    const originalLabels = buttons.map(item => item.innerText);
    const scroller = document.querySelector('.main-content');
    const savedScrollTop = scroller ? scroller.scrollTop : 0;

    pendingReviewSubmissions.add(itemId);
    actions.dataset.submitting = 'true';
    buttons.forEach(item => {
        item.disabled = true;
        item.classList.remove('is-selected');
        item.setAttribute('aria-pressed', 'false');
    });
    button.classList.add('is-selected');
    button.setAttribute('aria-pressed', 'true');
    button.innerText = '记录中';
    try {
        const res = await fetch(`/api/review-items/${itemId}/submit`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ score })
        });
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || '提交失败');
        const updatedLoop = await fetchLearningLoop();
        renderLearningLoop(updatedLoop);
        requestAnimationFrame(() => {
            if (scroller) scroller.scrollTop = savedScrollTop;
        });
        loadAdaptivePanel();
        loadStreakHeatmap();
    } catch (err) {
        actions.dataset.submitting = 'false';
        buttons.forEach((item, index) => {
            item.innerText = originalLabels[index];
            item.disabled = false;
            item.classList.remove('is-selected');
            item.setAttribute('aria-pressed', 'false');
        });
        alert(`提交失败：${err.message}`);
    } finally {
        pendingReviewSubmissions.delete(itemId);
    }
}

function reviewTypeLabel(type) {
    const labels = {
        topic: '考点复现',
        question: '自测题',
        mistake: '错题回炉'
    };
    return labels[type] || '复习项';
}

function modeLabel(mode) {
    if (mode === 'rescue') return '极限抢救（自动）';
    if (mode === 'cram') return '冲刺压缩（自动）';
    return '常规复习模式';
}

function formatHoursLeft(hours) {
    if (hours === null || hours === undefined) return '剩余时间未设置';
    if (hours <= 0) return '考试已到或今天考试';
    if (hours < 24) return `约 ${Math.ceil(hours)} 小时`;
    return `约 ${Math.ceil(hours / 24)} 天`;
}

function formatDueAt(value) {
    if (!value) return '立即';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return date.toLocaleString();
}

function formatCountdown(value) {
    if (value === "未设置" || value === null || value === undefined || value === '') return "∞";
    if (typeof value === 'number') return `${value}天`;
    return String(value);
}

async function loadStreakHeatmap() {
    const res = await fetch(`/api/courses/${currentCourseId}/streak`);
    const data = await res.json(); // [{date, count}]
    
    const grid = document.getElementById('streak-heatmap');
    grid.innerHTML = '';
    
    // Generate 21 days
    let today = new Date();
    const map = new Map(data.map(d => [d.date, d.count]));
    
    for(let i=20; i>=0; i--) {
        let d = new Date(today);
        d.setDate(d.getDate() - i);
        let iso = d.toISOString().split('T')[0];
        let count = map.get(iso) || 0;
        
        let level = '';
        if(count > 0 && count < 5) level = 'level-1';
        else if (count >= 5 && count < 15) level = 'level-2';
        else if (count >= 15) level = 'level-3';
        
        grid.innerHTML += `<div class="streak-day ${level}" title="${iso}: ${count}题"></div>`;
    }
}

async function loadMaterials() {
    const res = await fetch(`/api/courses/${currentCourseId}/materials`);
    const mats = await res.json();
    const list = document.getElementById('materials-list');
    list.innerHTML = mats.map(m => `
        <article class="glass-panel material-card">
            <div class="material-main">
                <strong class="material-filename" title="${escapeHtml(m.filename || '未命名资料')}">${escapeHtml(m.filename || '未命名资料')}</strong>
                <div class="material-meta">${escapeHtml(m.material_type || '其他资料')} · ${escapeHtml(new Date(m.created_at).toLocaleString())}</div>
            </div>
            <span class="material-status">${escapeHtml(m.weight_level || 'C')} 级 · 已解析</span>
        </article>
    `).join('');
}

async function loadMistakes() {
    const res = await fetch(`/api/courses/${currentCourseId}/mistakes`);
    const mistakes = await res.json();
    const list = document.getElementById('mistakes-list');
    
    if(mistakes.length === 0) {
        list.innerHTML = '<p class="text-secondary text-center mt-4">太棒了！你的错题靶场干干净净。</p>';
        return;
    }
    
    list.innerHTML = mistakes.map(m => `
        <div class="task-item flex-col" style="align-items:flex-start;">
            <div class="w-full flex justify-between">
                <span class="text-danger" style="font-weight:600;">[得分 ${m.score}]</span>
                <span class="text-secondary" style="font-size:0.8rem;">${new Date(m.created_at).toLocaleString()}</span>
            </div>
            <p class="mt-4" style="font-weight:500;">我的答案: ${m.user_answer}</p>
            <p class="text-secondary mt-4" style="font-size:0.9rem;">参考答案: ${m.correct_answer.substring(0,100)}...</p>
        </div>
    `).join('');
}

async function loadExamStrategy(force = false) {
    const endpoint = force ? 'generate-exam-strategy' : 'exam-strategy';
    const target = document.getElementById('strategy-result');
    target.innerHTML = renderLoadingState('正在读取考试策略', '正在加载资料可信度、题型结构和冲分建议。');
    try {
        const res = await fetch(`/api/courses/${currentCourseId}/${endpoint}`, force ? {method: 'POST'} : undefined);
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || '读取考试策略失败');
        target.innerHTML = renderExamStrategy(data);
    } catch (err) {
        target.innerHTML = renderErrorState('考试策略读取失败', err.message);
    }
}

async function loadOpenBookIndex(force = false) {
    const endpoint = force ? 'generate-open-book-index' : 'open-book-index';
    const target = document.getElementById('open-book-result');
    target.innerHTML = renderLoadingState('正在读取开卷索引', '正在加载关键词、页码和现场定位表。');
    try {
        const res = await fetch(`/api/courses/${currentCourseId}/${endpoint}`, force ? {method: 'POST'} : undefined);
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || '读取开卷索引失败');
        target.innerHTML = renderOpenBookIndex(data);
    } catch (err) {
        target.innerHTML = renderErrorState('开卷索引读取失败', err.message);
    }
}

// Flashcard Engine Logic
async function loadPracticeEngine() {
    const res = await fetch(`/api/courses/${currentCourseId}/questions`);
    currentQuestions = await res.json();
    
    if(currentQuestions.length > 0) {
        document.getElementById('practice-empty').style.display = 'none';
        document.getElementById('practice-area').style.display = 'block';
        currentFlashcardIndex = 0;
        renderFlashcard();
    } else {
        document.getElementById('practice-empty').style.display = 'block';
        document.getElementById('practice-area').style.display = 'none';
    }
}

function renderFlashcard() {
    if(currentFlashcardIndex >= currentQuestions.length) {
        document.getElementById('practice-area').innerHTML = `
            <div class="glass-panel text-center">
                <h2>🎉 今日刷题任务完成！</h2>
                <p class="text-secondary mt-4">去指挥中心看看你的热力图吧。</p>
            </div>
        `;
        return;
    }
    
    const q = currentQuestions[currentFlashcardIndex];
    document.getElementById('practice-progress').innerText = `进度: ${currentFlashcardIndex + 1} / ${currentQuestions.length}`;
    
    const fc = document.getElementById('flashcard');
    fc.classList.remove('is-flipped');
    
    document.getElementById('fc-type').innerText = `[${q.type || q.q_type}] 难度: ${q.difficulty}`;
    document.getElementById('fc-question').innerText = q.question_text;
    document.getElementById('fc-answer').innerText = q.answer_full || q.answer_short || '暂无答案';
    
    document.getElementById('fc-actions').classList.remove('visible');
    document.getElementById('fc-teach-back-section').style.display = 'none';
    
    document.getElementById('tb-user-answer').value = '';
    document.getElementById('tb-result').innerHTML = '';
}

window.nextCard = function(ease) {
    // ease = 'hard' or 'easy', could log to server here
    currentFlashcardIndex++;
    setTimeout(renderFlashcard, 300); // Wait for unflip animation
}

window.handleTask = function(type, payload = '') {
    if(type === 'mistake') {
        document.querySelector('.nav-item[data-target="mistakes"]').click();
    } else if(type === 'source-chat') {
        document.querySelector('.nav-item[data-target="source-chat"]').click();
    } else if(type === 'studio') {
        document.querySelector('.nav-item[data-target="studio"]').click();
    } else if(type === 'resources') {
        document.querySelector('.nav-item[data-target="resources"]').click();
    } else if(type === 'resource') {
        document.querySelector('.nav-item[data-target="resources"]').click();
        setTimeout(() => focusResourceCard(payload), 80);
    } else if(type === 'learning-loop') {
        document.querySelector('.nav-item[data-target="learning-loop"]').click();
    } else if(type === 'practice') {
        document.querySelector('.nav-item[data-target="practice"]').click();
        document.getElementById('btn-generate-questions').click();
    } else if(type === 'materials') {
        document.querySelector('.nav-item[data-target="materials"]').click();
    } else if(type === 'knowledge-map') {
        document.querySelector('.nav-item[data-target="knowledge-map"]').click();
        document.getElementById('btn-generate-map').click();
    } else if(type === 'open-book') {
        document.querySelector('.nav-item[data-target="open-book"]').click();
        document.getElementById('btn-generate-open-book').click();
    } else if(type === 'exam-pack') {
        document.querySelector('.nav-item[data-target="exam-pack"]').click();
        document.getElementById('btn-generate-pack').click();
    }
}

window.focusResourceCard = function(resourceId) {
    if (!resourceId) return;
    const target = document.getElementById(`resource-${resourceId}`);
    if (!target) return;
    target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    target.classList.add('resource-card-focus');
    setTimeout(() => target.classList.remove('resource-card-focus'), 1600);
}

function renderSourceRefs(refs, topicName = '') {
    if(!refs.length) return '<span class="text-secondary" style="font-size:0.8rem;">暂无来源</span>';
    return refs.slice(0, 3).map(ref => {
        const payload = {...ref};
        if (topicName && !payload.topic) payload.topic = topicName;
        return `
        <button type="button" class="source-chip" onclick="showSourceEvidenceFromEncoded('${sourcePayload(payload)}')">
            ${ref.weight || 'C'}级 · ${ref.material || '资料'} p.${ref.page || 1}
        </button>
    `;
    }).join('');
}

function renderWarRoom(warRoom) {
    const panel = document.getElementById('war-room-panel');
    const topics = warRoom.top_topics || [];
    const summary = warRoom.material_summary || {};
    const weights = summary.weights || {};
    const resourceSummary = warRoom.resource_summary || {};
    const resourceCoverage = resourceSummary.topic_count
        ? `${resourceSummary.covered_topic_count || 0}/${resourceSummary.topic_count}`
        : '--';
    panel.innerHTML = `
        <section class="glass-panel compact-panel war-room-primary">
            <div class="war-room-label">${modeLabel(warRoom.mode || 'normal')}</div>
            <h3>${escapeHtml(warRoom.headline || '保持常规冲刺')}</h3>
            <p class="mt-4">${escapeHtml(warRoom.primary_goal || '')}</p>
            <div class="war-room-notes mt-4">
                ${(warRoom.rationale || []).map(note => `<p>${escapeHtml(note)}</p>`).join('')}
            </div>
        </section>
        <section class="glass-panel compact-panel">
            <h4>资料可信度</h4>
            <div class="metric-row"><span>已入库资料</span><strong>${summary.total || 0}</strong></div>
            <div class="metric-row"><span>S/A 老师资料</span><strong>${summary.has_teacher_core ? '有' : '缺'}</strong></div>
            <div class="metric-row"><span>考试范围</span><strong>${summary.has_notice ? '有' : '缺'}</strong></div>
            <div class="metric-row"><span>往年题</span><strong>${summary.has_past_exam ? '有' : '缺'}</strong></div>
            <div class="pill-row">${renderWeightPills(weights)}</div>
        </section>
        <section class="glass-panel compact-panel war-room-topics">
            <h4>必守考点</h4>
            <div class="topic-folder-grid">
                ${topics.length ? topics.map(topic => `
                    <details class="topic-folder">
                        <summary>
                            <span class="importance-badge">${escapeHtml(topic.importance || 'B')}</span>
                            <strong>${escapeHtml(compactText(topic.name, 14))}</strong>
                            <small>${Number(topic.mastery_score || 0).toFixed(1)} / 5</small>
                        </summary>
                        <div class="topic-folder-body">
                            <p>${escapeHtml(compactText(topic.summary || '优先按老师资料复习这个考点。', 90))}</p>
                            <div>${renderSourceRefs(topic.source_refs || [], topic.name)}</div>
                        </div>
                    </details>
                `).join('') : '<p class="text-secondary">先生成知识地图。</p>'}
            </div>
        </section>
        <section class="glass-panel compact-panel">
            <h4>在线研究</h4>
            <div class="metric-row"><span>候选资料</span><strong>${resourceSummary.total || 0}</strong></div>
            <div class="metric-row"><span>先看/选看</span><strong>${resourceSummary.must_watch || 0}/${resourceSummary.optional || 0}</strong></div>
            <div class="metric-row"><span>考点覆盖</span><strong>${resourceCoverage}</strong></div>
            ${resourceSummary.top_resource && resourceSummary.top_resource.title ? `
                <p class="text-secondary mt-4">${escapeHtml(resourceSummary.top_resource.watch_priority || '备查')} · ${escapeHtml(resourceSummary.top_resource.platform || '')}</p>
                <strong>${escapeHtml(compactText(resourceSummary.top_resource.title, 42))}</strong>
            ` : '<p class="text-secondary mt-4">还没有在线研究结果。</p>'}
            <button class="btn btn-secondary mt-4 w-full" onclick="handleTask('resources')" style="width:100%;">进入资源研究</button>
        </section>
    `;
    setupTopicFolderPopovers(panel);
}

function setupTopicFolderPopovers(panel) {
    panel.querySelectorAll('.topic-folder').forEach(folder => {
        folder.addEventListener('toggle', () => {
            if (!folder.open) return;
            panel.querySelectorAll('.topic-folder[open]').forEach(other => {
                if (other !== folder) other.open = false;
            });
            requestAnimationFrame(() => positionTopicFolderPopover(folder));
        });
    });
}

function positionTopicFolderPopover(folder) {
    if (!folder.open) return;
    const grid = folder.closest('.topic-folder-grid');
    const body = folder.querySelector('.topic-folder-body');
    const summary = folder.querySelector('summary');
    if (!grid || !body || !summary) return;

    const folderRect = folder.getBoundingClientRect();
    const width = Math.min(360, window.innerWidth - 24);
    const idealLeft = folderRect.left + (folderRect.width - width) / 2;
    const viewportLeft = Math.max(12, Math.min(idealLeft, window.innerWidth - width - 12));

    body.style.width = `${width}px`;
    body.style.left = `${viewportLeft - folderRect.left}px`;
    body.style.top = `${summary.offsetHeight + 8}px`;
    body.style.bottom = 'auto';
    body.style.translate = '0 0';

    const bodyRect = body.getBoundingClientRect();
    if (bodyRect.bottom > window.innerHeight - 12 && folderRect.top - bodyRect.height - 8 >= 12) {
        body.style.top = 'auto';
        body.style.bottom = `${folderRect.height + 8}px`;
    }
}

function renderCramWindows(windows) {
    const panel = document.getElementById('cram-window-panel');
    if (!windows.length) {
        panel.innerHTML = '<h3 class="mb-4">24h / 6h / 2h 自动临考方案</h3><p class="text-secondary">先选择课程。</p>';
        return;
    }
    panel.innerHTML = `
        <div class="index-toolbar">
            <h3>24h / 6h / 2h 自动临考方案</h3>
            <button class="btn btn-secondary" onclick="handleTask('exam-pack')">生成考前包</button>
        </div>
        <div class="cram-window-grid">
            ${windows.map(item => `
                <article class="cram-window">
                    <div class="cram-window-time">${escapeHtml(item.window)}</div>
                    <h4>${escapeHtml(item.title)}</h4>
                    <p>${escapeHtml(item.goal)}</p>
                    <ul>
                        ${(item.actions || []).map(action => `<li>${escapeHtml(action)}</li>`).join('')}
                    </ul>
                </article>
            `).join('')}
        </div>
    `;
}

function renderEvidenceHub(evidence) {
    const panel = document.getElementById('evidence-hub-panel');
    if (!evidence.length) {
        panel.innerHTML = '<h3 class="mb-4">证据定位</h3><p class="text-secondary">上传资料并生成知识地图后显示。</p>';
        return;
    }
    panel.innerHTML = `
        <div class="index-toolbar">
            <h3>证据定位</h3>
            <button class="btn btn-secondary" onclick="handleTask('open-book')">生成开卷索引</button>
        </div>
        <div class="evidence-grid">
            ${evidence.map(item => `
                <button type="button" class="evidence-card" onclick="showSourceEvidenceFromEncoded('${sourcePayload(item)}')">
                    <span class="importance-badge">${escapeHtml(item.importance || item.weight || 'B')}</span>
                    <strong>${escapeHtml(item.topic || '资料证据')}</strong>
                    <small>${escapeHtml(item.weight || 'C')}级 · ${escapeHtml(item.material || '资料')} p.${escapeHtml(String(item.page || 1))}</small>
                    <p>${escapeHtml(compactText(item.snippet || '', 80))}</p>
                </button>
            `).join('')}
        </div>
    `;
}

function sourcePayload(ref) {
    const payload = {
        topic: ref.topic || '',
        importance: ref.importance || '',
        citation_id: ref.citation_id || ref.id || '',
        chunk_id: ref.chunk_id || '',
        material_id: ref.material_id || '',
        material: ref.material || '资料',
        material_type: ref.material_type || '',
        page: ref.page || ref.page_number || 1,
        page_number: ref.page_number || ref.page || 1,
        slide: ref.slide || ref.slide_number || '',
        slide_number: ref.slide_number || ref.slide || '',
        section_title: ref.section_title || '',
        weight: ref.weight || 'C',
        snippet: ref.snippet || ref.quote || '',
        quote: ref.quote || ref.snippet || '',
        char_start: ref.char_start ?? '',
        char_end: ref.char_end ?? '',
        retrieval_run_id: ref.retrieval_run_id || '',
        retrieval_score: ref.retrieval_score ?? '',
        vector_score: ref.vector_score ?? '',
        retrieval_sources: ref.retrieval_sources || [],
        embedding_model: ref.embedding_model || '',
        embedding_provider: ref.embedding_provider || '',
        token_count: ref.token_count ?? '',
        verifier_status: ref.verifier_status || '',
        confidence: ref.confidence ?? '',
        reason: ref.reason || ''
    };
    return encodeURIComponent(JSON.stringify(payload));
}

function sourceLocation(ref) {
    if (ref.slide || ref.slide_number) return `slide ${ref.slide || ref.slide_number}`;
    return `p.${ref.page || ref.page_number || 1}`;
}

function citationStatusLabel(ref) {
    const status = ref.verifier_status || '';
    if (status === 'verified') return '已核验';
    if (status === 'normalized_verified') return '弱核验';
    if (status === 'unverified') return '需复核';
    if (status === 'missing_quote') return '无摘录';
    return '来源';
}

function citationStatusClass(ref) {
    const status = ref.verifier_status || '';
    if (status === 'verified') return 'citation-status citation-status-ok';
    if (status === 'normalized_verified') return 'citation-status citation-status-warn';
    if (status === 'unverified' || status === 'missing_quote') return 'citation-status citation-status-danger';
    return 'citation-status';
}

function compactText(value, max = 100) {
    const text = String(value || '').replace(/\s+/g, ' ').trim();
    return text.length > max ? `${text.slice(0, max)}...` : text;
}

window.showSourceEvidenceFromEncoded = function(encoded) {
    let ref = {};
    try {
        ref = JSON.parse(decodeURIComponent(encoded));
    } catch (err) {
        ref = {};
    }
    const body = document.getElementById('source-modal-body');
    const confidence = ref.confidence === '' ? '--' : `${Math.round(Number(ref.confidence) * 100)}%`;
    const range = ref.char_start !== '' && ref.char_end !== '' ? `${ref.char_start} - ${ref.char_end}` : '未记录';
    body.innerHTML = `
        <div class="source-modal-grid">
            <div class="metric-row"><span>考点</span><strong>${escapeHtml(ref.topic || '未标注')}</strong></div>
            <div class="metric-row"><span>资料</span><strong>${escapeHtml(ref.material || '资料')}</strong></div>
            <div class="metric-row"><span>类型</span><strong>${escapeHtml(ref.material_type || '课程资料')}</strong></div>
            <div class="metric-row"><span>位置</span><strong>${escapeHtml(ref.weight || 'C')}级 · ${escapeHtml(sourceLocation(ref))}</strong></div>
            <div class="metric-row"><span>章节</span><strong>${escapeHtml(ref.section_title || '未标注')}</strong></div>
            <div class="metric-row"><span>核验</span><strong>${escapeHtml(citationStatusLabel(ref))} · ${escapeHtml(confidence)}</strong></div>
            <div class="metric-row"><span>字符范围</span><strong>${escapeHtml(range)}</strong></div>
            <div class="metric-row"><span>引用 ID</span><strong>${escapeHtml(ref.citation_id || ref.chunk_id || '未记录')}</strong></div>
            <div class="metric-row"><span>检索运行</span><strong>${escapeHtml(ref.retrieval_run_id || '未记录')}</strong></div>
            <div class="metric-row"><span>检索分</span><strong>${escapeHtml(ref.retrieval_score === '' ? '--' : ref.retrieval_score)}</strong></div>
            <div class="metric-row"><span>向量分</span><strong>${escapeHtml(ref.vector_score === '' ? '--' : ref.vector_score)}</strong></div>
            <div class="metric-row"><span>召回源</span><strong>${escapeHtml((ref.retrieval_sources || []).join(' / ') || '未记录')}</strong></div>
            <div class="metric-row"><span>向量模型</span><strong>${escapeHtml(ref.embedding_model || 'local-hash-v1')}</strong></div>
        </div>
        <div class="source-snippet">${escapeHtml(ref.snippet || ref.quote || '暂无摘录。')}</div>
        ${ref.reason ? `<p class="source-reason">${escapeHtml(ref.reason)}</p>` : ''}
    `;
    document.getElementById('modal-source').classList.add('active');
};

function renderExamStrategy(data) {
    const groups = data.topic_groups || {};
    const materialSummary = data.material_summary || {};
    const highest = data.highest_priority_topics || [];
    const weak = data.weak_topics || [];
    const ladder = data.score_ladder || {};
    const nextActions = data.next_actions || [];
    const qdist = data.question_type_distribution || {};
    const style = data.style || {};
    return `
        <div class="strategy-hero glass-panel">
            <div>
                <div class="text-secondary">策略可信度</div>
                <div class="strategy-confidence">${escapeHtml(data.confidence || '低')}</div>
            </div>
            <div>
                <div class="text-secondary">考试类型</div>
                <strong>${escapeHtml(data.exam_type || '未明确')}</strong>
            </div>
            <div>
                <div class="text-secondary">目标</div>
                <strong>${escapeHtml(data.remaining_time || '--')} · ${escapeHtml(data.target_score || '--')}</strong>
            </div>
        </div>

        <div class="strategy-grid">
            <section class="glass-panel compact-panel">
                <h4>资料权重</h4>
                <div class="metric-row"><span>总资料</span><strong>${materialSummary.total || 0}</strong></div>
                <div class="metric-row"><span>S/A 级资料</span><strong>${materialSummary.teacher_materials || 0}</strong></div>
                <div class="metric-row"><span>考试通知</span><strong>${materialSummary.has_notice ? '已发现' : '缺失'}</strong></div>
                <div class="metric-row"><span>往年题</span><strong>${materialSummary.has_past_exam ? '已发现' : '缺失'}</strong></div>
                <div class="pill-row">${renderWeightPills(materialSummary.by_weight || {})}</div>
            </section>

            <section class="glass-panel compact-panel">
                <h4>题型结构</h4>
                ${Object.keys(qdist).length ? Object.entries(qdist).map(([key, value]) => `
                    <div class="metric-row"><span>${escapeHtml(key)}</span><strong>${value}</strong></div>
                `).join('') : '<p class="text-secondary">暂无题库</p>'}
                <div class="pill-row">${(style.labels || []).map(label => `<span class="pill">${escapeHtml(label)}</span>`).join('')}</div>
            </section>

            <section class="glass-panel compact-panel">
                <h4>冲分阶梯</h4>
                ${renderLadder('及格', ladder.pass)}
                ${renderLadder('80+', ladder['80+'])}
                ${renderLadder('90+', ladder['90+'])}
            </section>

            <section class="glass-panel compact-panel">
                <h4>下一步</h4>
                ${(nextActions || []).map(action => `
                    <button class="task-button" onclick="handleTask('${escapeHtml(action.type)}')">${escapeHtml(action.title)}</button>
                `).join('')}
            </section>
        </div>

        <section class="glass-panel compact-panel">
            <h4>最高优先级考点</h4>
            <div class="topic-strip">
                ${highest.length ? highest.map(topic => `
                    <article class="topic-chip">
                        <strong>${escapeHtml(topic.name)}</strong>
                        <span>${escapeHtml((topic.possible_question_types || []).join(' / ') || '简答题')}</span>
                        <small>${renderSourceRefs(topic.source_refs || [], topic.name)}</small>
                    </article>
                `).join('') : '<p class="text-secondary">先生成知识地图</p>'}
            </div>
        </section>

        <section class="glass-panel compact-panel">
            <h4>风险提示</h4>
            ${(data.risk_notes || []).map(note => `<p class="risk-line">${escapeHtml(note)}</p>`).join('')}
            ${weak.length ? `<p class="risk-line">薄弱高优先级考点：${weak.map(item => escapeHtml(item.name)).join('、')}</p>` : ''}
        </section>
    `;
}

function renderOpenBookIndex(data) {
    const rows = data.rows || [];
    if (!rows.length) {
        return '<div class="glass-panel"><p class="text-secondary">先上传资料并生成知识地图。</p></div>';
    }
    return `
        <div class="glass-panel compact-panel">
            <div class="index-toolbar">
                <strong>${escapeHtml(data.course_name || '课程')}</strong>
                <span>${escapeHtml(data.exam_type || '未明确')}</span>
            </div>
            <div class="index-table">
                ${rows.map(row => `
                    <article class="index-row">
                        <div class="index-topic">
                            <span class="importance-badge">${escapeHtml(row.importance || 'B')}</span>
                            <strong>${escapeHtml(row.topic)}</strong>
                            <small>${row.target_seconds || 60}s 内定位</small>
                        </div>
                        <div>
                            <div class="label">关键词</div>
                            <div class="pill-row">${(row.keywords || []).map(keyword => `<span class="pill">${escapeHtml(keyword)}</span>`).join('')}</div>
                        </div>
                        <div>
                            <div class="label">定位</div>
                            ${(row.locations || []).map(loc => `
                                <div class="location-line">
                                    <strong>${escapeHtml(loc.weight || 'C')}级</strong>
                                    <span>${escapeHtml(loc.material || '资料')} p.${escapeHtml(String(loc.page || 1))}</span>
                                </div>
                            `).join('')}
                        </div>
                        <div>
                            <div class="label">可能问法</div>
                            ${(row.likely_questions || []).map(q => `<p class="question-line">${escapeHtml(q)}</p>`).join('')}
                            <p class="answer-frame">${escapeHtml(row.answer_frame || '')}</p>
                        </div>
                    </article>
                `).join('')}
            </div>
        </div>
        <div class="glass-panel compact-panel">
            <h4>定位纪律</h4>
            ${(data.tips || []).map(tip => `<p class="risk-line">${escapeHtml(tip)}</p>`).join('')}
        </div>
    `;
}

function renderWeightPills(weights) {
    const entries = Object.entries(weights);
    if (!entries.length) return '<span class="pill">暂无资料</span>';
    return entries.map(([level, count]) => `<span class="pill">${escapeHtml(level)}级 ${count}</span>`).join('');
}

function renderLadder(label, items) {
    const list = Array.isArray(items) ? items : [];
    return `
        <div class="ladder-block">
            <strong>${escapeHtml(label)}</strong>
            <span>${list.map(item => escapeHtml(item)).join('、') || '待生成'}</span>
        </div>
    `;
}

function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#039;');
}
