// Global State
let currentCourseId = null;
let currentQuestions = [];
let currentFlashcardIndex = 0;

// Init
document.addEventListener('DOMContentLoaded', () => {
    loadCourses();
    setupNavigation();
    setupForms();
});

// Setup Navigation & Routing
function setupNavigation() {
    document.querySelectorAll('.nav-item').forEach(item => {
        item.addEventListener('click', (e) => {
            e.preventDefault();
            const target = e.currentTarget.getAttribute('data-target');
            switchView(target);
            
            // Update active state
            document.querySelectorAll('.nav-item').forEach(nav => nav.classList.remove('active'));
            e.currentTarget.classList.add('active');
            
            // Close mobile sidebar
            document.getElementById('main-sidebar').classList.remove('mobile-open');
        });
    });

    document.getElementById('btn-toggle-sidebar').addEventListener('click', () => {
        document.getElementById('main-sidebar').classList.toggle('mobile-open');
    });

    document.getElementById('course-selector').addEventListener('change', (e) => {
        currentCourseId = e.target.value;
        if (currentCourseId) {
            document.getElementById('btn-panic-mode').style.display = 'block';
            switchView('dashboard');
        } else {
            document.getElementById('btn-panic-mode').style.display = 'none';
            switchView('home');
        }
    });

    document.getElementById('btn-panic-mode').addEventListener('click', () => {
        document.body.classList.toggle('panic-mode');
        if (document.body.classList.contains('panic-mode')) {
            alert("🚨 极限抢救模式启动！系统将只展示必须掌握的Top核心知识点！");
            document.querySelector('.nav-item[data-target="exam-pack"]').click();
            document.getElementById('btn-generate-pack').click();
        }
    });
}

function switchView(viewId) {
    document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
    const target = document.getElementById(`view-${viewId}`);
    if (target) {
        target.classList.add('active');
        document.getElementById('page-title').innerText = document.querySelector(`[data-target="${viewId}"]`).innerText.replace(/^[^\s]+\s/,'');
    }
    
    // Lazy load data
    if (!currentCourseId && viewId !== 'home') {
        alert("请先选择或新建一个课程！");
        switchView('home');
        return;
    }

    if (viewId === 'dashboard') loadDashboard();
    else if (viewId === 'materials') loadMaterials();
    else if (viewId === 'mistakes') loadMistakes();
}

// Setup Forms
function setupForms() {
    // Open Modals
    document.getElementById('btn-new-course').addEventListener('click', () => {
        document.getElementById('modal-new-course').classList.add('active');
    });
    document.getElementById('btn-settings').addEventListener('click', () => {
        document.getElementById('modal-settings').classList.add('active');
    });

    // Save Settings
    document.getElementById('form-settings').addEventListener('submit', async (e) => {
        e.preventDefault();
        const data = {
            api_key: document.getElementById('st-api-key').value,
            base_url: document.getElementById('st-base-url').value
        };
        const btn = e.target.querySelector('button[type="submit"]');
        btn.innerText = '保存中...';
        await fetch('/api/settings', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(data)
        });
        btn.innerText = '保存配置';
        document.getElementById('modal-settings').classList.remove('active');
        alert("配置已更新！真正的 AI 大模型已激活！");
    });

    // New Course
    document.getElementById('form-new-course').addEventListener('submit', async (e) => {
        e.preventDefault();
        const data = {
            name: document.getElementById('nc-name').value,
            university: document.getElementById('nc-uni').value,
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
        const originalText = btn.innerText;
        btn.innerText = '上传解析中...';
        btn.disabled = true;

        await fetch(`/api/courses/${currentCourseId}/materials/upload`, {
            method: 'POST',
            body: formData
        });

        btn.innerText = originalText;
        btn.disabled = false;
        fileInput.value = '';
        loadMaterials();
        alert("上传并解析注入成功！");
    });

    // Action Buttons
    document.getElementById('btn-generate-map').addEventListener('click', async (e) => {
        e.target.innerText = '正在生成...';
        await fetch(`/api/courses/${currentCourseId}/generate-knowledge-map`, { method: 'POST' });
        const res = await fetch(`/api/courses/${currentCourseId}/knowledge-map`);
        const data = await res.json();
        const list = document.getElementById('knowledge-map-list');
        list.innerHTML = data.map(node => `
            <div class="glass-panel">
                <h4 class="text-accent">${node.topic}</h4>
                <p class="mt-4">${node.summary}</p>
                <div class="mt-4"><span style="background:var(--accent);padding:2px 8px;border-radius:12px;font-size:0.8rem;">重要度: ${node.importance}/10</span></div>
            </div>
        `).join('');
        e.target.innerText = '生成完成';
    });

    document.getElementById('btn-generate-plan').addEventListener('click', async (e) => {
        e.target.innerText = '正在排兵布阵...';
        const req = {
            time_left: document.getElementById('plan-time').value,
            target_score: document.getElementById('plan-score').value,
            current_level: document.getElementById('plan-level').value
        };
        const res = await fetch(`/api/courses/${currentCourseId}/generate-study-plan`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(req)
        });
        const data = await res.json();
        const div = document.getElementById('plan-result');
        div.style.display = 'block';
        div.innerHTML = marked.parse(data.plan.plan_markdown || data.plan);
        e.target.innerText = '生成作战计划';
    });

    document.getElementById('btn-generate-questions').addEventListener('click', async (e) => {
        e.target.innerText = '正在构建题库...';
        await fetch(`/api/courses/${currentCourseId}/generate-questions`, { method: 'POST' });
        await loadPracticeEngine();
        e.target.innerText = '重新生成题库';
    });

    document.getElementById('btn-discover-resources').addEventListener('click', async (e) => {
        e.target.innerText = '正在全网搜寻...';
        const res = await fetch(`/api/courses/${currentCourseId}/discover-resources`, { method: 'POST' });
        const data = await res.json();
        const list = document.getElementById('resources-list');
        list.innerHTML = data.map(r => `
            <div class="glass-panel">
                <h4><a href="${r.url}" target="_blank" class="text-accent">${r.title}</a></h4>
                <p class="text-secondary mt-4" style="font-size:0.9rem;">来源: ${r.platform}</p>
                <p class="mt-4">${r.reason}</p>
                <div class="mt-4" style="font-size:0.8rem; border:1px solid var(--border); padding:4px 8px; border-radius:4px; display:inline-block;">适用: ${r.use_case}</div>
            </div>
        `).join('');
        e.target.innerText = '搜寻完成';
    });

    document.getElementById('btn-generate-pack').addEventListener('click', async (e) => {
        e.target.innerText = '正在提炼精华...';
        const res = await fetch(`/api/courses/${currentCourseId}/generate-exam-pack`, { method: 'POST' });
        const data = await res.json();
        const div = document.getElementById('pack-result');
        div.style.display = 'block';
        if (document.body.classList.contains('panic-mode')) {
            div.innerHTML = `<div class="panic-card p-4"><h3>🚨 极速突击精华</h3>${marked.parse(data.pack_markdown)}</div>`;
        } else {
            div.innerHTML = marked.parse(data.pack_markdown);
        }
        e.target.innerText = '提炼完成';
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

        e.target.innerText = '智能批改中...';
        const res = await fetch(`/api/questions/${q.id}/submit-answer`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({answer: ans})
        });
        const data = await res.json();
        
        const resDiv = document.getElementById('tb-result');
        const isGood = data.score >= 7.0;
        resDiv.innerHTML = `
            <div class="feedback-bubble ${isGood ? '' : 'danger'}">
                <div style="font-weight:700;font-size:1.2rem;">得分: ${data.score} / 10</div>
                <p class="mt-4">${data.feedback}</p>
                ${data.missing_points.length > 0 ? `<p class="mt-4" style="color:var(--danger)">缺失采分点: ${data.missing_points.join(', ')}</p>` : ''}
            </div>
        `;
        e.target.innerText = '重新提交';
        document.getElementById('flashcard').classList.add('is-flipped');
        document.getElementById('fc-actions').classList.add('visible');
    });
}

// Data Loaders
async function loadCourses() {
    const res = await fetch('/api/courses');
    const courses = await res.json();
    const selector = document.getElementById('course-selector');
    selector.innerHTML = '<option value="">-- 选择课程 --</option>';
    courses.forEach(c => {
        const opt = document.createElement('option');
        opt.value = c.id;
        opt.innerText = c.name;
        selector.appendChild(opt);
    });
}

async function loadDashboard() {
    const res = await fetch(`/api/courses/${currentCourseId}/dashboard`);
    if(!res.ok) return;
    const data = await res.json();
    
    document.getElementById('dash-course-name').innerText = data.course_name;
    document.getElementById('dash-countdown').innerText = data.days_until_exam === "未设置" ? "∞" : `${data.days_until_exam}天`;
    document.getElementById('dash-today-answered').innerText = data.today_answered;
    document.getElementById('dash-mastery').innerText = `${data.mastery_percent}%`;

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
        <div class="glass-panel" style="display:flex; justify-content:space-between; align-items:center;">
            <div>
                <strong>${m.filename}</strong>
                <div class="text-secondary" style="font-size:0.8rem; margin-top:4px;">${new Date(m.created_at).toLocaleString()}</div>
            </div>
            <span class="text-success">已解析</span>
        </div>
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
    
    document.getElementById('fc-type').innerText = `[${q.q_type}] 难度: ${q.difficulty}`;
    document.getElementById('fc-question').innerText = q.question_text;
    document.getElementById('fc-answer').innerText = q.answer_full;
    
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

window.handleTask = function(type) {
    if(type === 'mistake') {
        document.querySelector('.nav-item[data-target="mistakes"]').click();
    } else if(type === 'practice') {
        document.querySelector('.nav-item[data-target="practice"]').click();
        document.getElementById('btn-generate-questions').click();
    }
}
