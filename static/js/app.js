class TooltipManager {
    constructor() {
        this.currentTooltip = null;
        this.currentElement = null;
        this.scrollHandler = null;
    }

    show(element, content) {
        this.hide();
        const tooltip = document.createElement('div');
        tooltip.className = 'custom-tooltip';
        tooltip.innerHTML = content;
        document.body.appendChild(tooltip);
        this.currentElement = element;
        this.currentTooltip = tooltip;
        this.updateTooltipPosition(tooltip, element);
        this.addScrollListener();
        requestAnimationFrame(() => tooltip.classList.add('show'));
    }

    hide() {
        if (this.currentTooltip && this.currentTooltip.parentNode) {
            this.currentTooltip.parentNode.removeChild(this.currentTooltip);
        }
        this.currentTooltip = null;
        this.currentElement = null;
        this.removeScrollListener();
    }

    updateTooltipPosition(tooltip, element) {
        const rect = element.getBoundingClientRect();
        const tooltipRect = tooltip.getBoundingClientRect();
        let top = rect.top - tooltipRect.height - 12;
        let left = rect.left + (rect.width / 2) - (tooltipRect.width / 2);
        tooltip.classList.remove('tooltip-top', 'tooltip-bottom');
        if (top < 10) {
            top = rect.bottom + 12;
            tooltip.classList.add('tooltip-bottom');
        } else {
            tooltip.classList.add('tooltip-top');
        }
        if (left < 10) left = 10;
        if (left + tooltipRect.width > window.innerWidth - 10) {
            left = window.innerWidth - tooltipRect.width - 10;
        }
        tooltip.style.top = `${top}px`;
        tooltip.style.left = `${left}px`;
    }

    addScrollListener() {
        this.removeScrollListener();
        this.scrollHandler = () => {
            if (this.currentTooltip && this.currentElement) {
                this.updateTooltipPosition(this.currentTooltip, this.currentElement);
            }
        };
        window.addEventListener('scroll', this.scrollHandler, { passive: true });
        window.addEventListener('resize', this.scrollHandler, { passive: true });
    }

    removeScrollListener() {
        if (this.scrollHandler) {
            window.removeEventListener('scroll', this.scrollHandler);
            window.removeEventListener('resize', this.scrollHandler);
            this.scrollHandler = null;
        }
    }
}

class NetcupMonitor {
    constructor() {
        this.isAuthenticated = false;
        this.tooltipManager = new TooltipManager();
        this.refreshInterval = null;
        this.showIPs = true;
        this.confirmedAction = null;
        this.lastRenderedData = null;
        this.configData = null;
    }

    init() {
        this.bindEvents();
        this.initializeStats();
        this.checkAuthStatus();
        this.startAutoRefresh();
        this.initializeTooltips();
    }

    bindEvents() {
        document.getElementById('tab-monitor-btn').addEventListener('click', () => this.switchTab('monitor'));
        document.getElementById('tab-config-btn').addEventListener('click', () => this.switchTab('config'));
        document.getElementById('logout-btn').addEventListener('click', () => this.logout());
        document.getElementById('ip-toggle-btn').addEventListener('click', () => this.toggleIPDisplay());
        document.getElementById('refresh-btn').addEventListener('click', () => this.triggerRefresh());
        document.getElementById('clear-whitelist-btn').addEventListener('click', () => this.showClearWhitelistConfirm());
        document.getElementById('manual-whitelist-add-btn').addEventListener('click', () => this.addWhitelistFromInput());

        document.getElementById('load-config-btn').addEventListener('click', () => this.loadConfig());
        document.getElementById('save-config-btn').addEventListener('click', () => this.saveConfig());
        document.getElementById('reload-config-btn').addEventListener('click', () => this.reloadConfigRuntime());
        document.getElementById('add-account-btn').addEventListener('click', () => this.addAccount());

        document.getElementById('confirm-action').addEventListener('click', () => this.executeConfirmedAction());
        document.getElementById('cancel-action').addEventListener('click', () => this.hideConfirmModal());
    }

    initializeStats() {
        document.getElementById('total-servers').textContent = '0';
        document.getElementById('normal-servers').textContent = '0';
        document.getElementById('throttled-servers').textContent = '0';
    }

    async checkAuthStatus() {
        try {
            const response = await fetch('/api/auth/status');
            const data = await response.json();
            this.updateAuthUI(data.authenticated);
            if (data.authenticated) {
                this.loadInitialData();
            }
        } catch (error) {
            this.updateAuthUI(false);
        }
    }

    updateAuthUI(authenticated) {
        this.isAuthenticated = authenticated;
        const disabled = !authenticated;
        ['refresh-btn', 'clear-whitelist-btn', 'manual-whitelist-add-btn', 'load-config-btn', 'save-config-btn', 'reload-config-btn', 'add-account-btn']
            .forEach(id => {
                const el = document.getElementById(id);
                if (el) el.disabled = disabled;
            });
        if (!authenticated && window.location.pathname === '/') {
            window.location.href = '/';
        }
    }

    async logout() {
        try {
            await fetch('/api/logout', { method: 'POST' });
        } finally {
            window.location.href = '/';
        }
    }

    switchTab(tabName) {
        const monitorPanel = document.getElementById('monitor-panel');
        const configPanel = document.getElementById('config-panel');
        const monitorBtn = document.getElementById('tab-monitor-btn');
        const configBtn = document.getElementById('tab-config-btn');
        if (tabName === 'config') {
            monitorPanel.classList.add('hidden');
            configPanel.classList.remove('hidden');
            monitorBtn.classList.remove('btn-primary');
            monitorBtn.classList.add('btn-outline');
            configBtn.classList.remove('btn-outline');
            configBtn.classList.add('btn-primary');
        } else {
            configPanel.classList.add('hidden');
            monitorPanel.classList.remove('hidden');
            configBtn.classList.remove('btn-primary');
            configBtn.classList.add('btn-outline');
            monitorBtn.classList.remove('btn-outline');
            monitorBtn.classList.add('btn-primary');
        }
    }

    toggleIPDisplay() {
        this.showIPs = !this.showIPs;
        document.getElementById('ip-toggle-btn').textContent = this.showIPs ? '隐藏IP' : '显示IP';
        this.updateIPDisplay();
    }

    updateIPDisplay() {
        document.querySelectorAll('td[data-ip]').forEach(cell => {
            const ip = cell.dataset.ip;
            cell.innerHTML = `<strong>${this.showIPs ? ip : '***.***.***.**'}</strong>`;
        });
    }

    async loadInitialData() {
        await this.loadServers();
        await this.loadStats();
        await this.loadWhitelist();
        await this.loadConfig();
    }

    async loadStats() {
        try {
            const response = await fetch('/api/stats');
            const data = await response.json();
            if (data.success) {
                document.getElementById('total-servers').textContent = data.data.total || 0;
                document.getElementById('normal-servers').textContent = data.data.normal || 0;
                document.getElementById('throttled-servers').textContent = data.data.throttled || 0;
            }
        } catch (error) {
            console.error(error);
        }
    }

    async loadServers(isAutoRefresh = false) {
        try {
            const response = await fetch('/api/servers');
            const data = await response.json();
            if (response.status === 401) {
                this.updateAuthUI(false);
                return;
            }
            if (data.success) {
                this.renderServersTable(data.data || []);
            } else if (!isAutoRefresh) {
                this.showMessage(data.message || '获取服务器数据失败', 'error');
            }
        } catch (error) {
            if (!isAutoRefresh) this.showMessage('网络错误，无法加载服务器数据', 'error');
        }
    }

    renderServersTable(servers) {
        const tbody = document.getElementById('servers-table-body');
        if (!servers.length) {
            tbody.innerHTML = '<tr><td colspan="12" class="text-center">暂无服务器数据</td></tr>';
            return;
        }
        tbody.innerHTML = servers.map(server => {
            const whitelistText = server.is_whitelisted ? '已加入' : '未加入';
            const whitelistClass = server.is_whitelisted ? 'whitelist-enabled' : 'whitelist-disabled';
            const throttleInfo = server.throttle_duration_info || { display: '暂无数据', status: 'no_history', tooltip: { start_time: '未知', end_time: '未知' } };
            return `
                <tr>
                    <td data-ip="${server.ip}"><strong>${this.showIPs ? server.ip : '***.***.***.**'}</strong></td>
                    <td>${server.account || '-'}</td>
                    <td><span class="badge ${this.getServerStatusClass(server.server_status)}">${this.getServerStatusText(server.server_status)}</span></td>
                    <td><span class="badge ${server.traffic_throttled ? 'status-throttled' : 'status-normal'}">${server.traffic_throttled ? '限速' : '正常'}</span></td>
                    <td><span class="badge ${this.getQbStatusClass(server.qb_status)}">${server.qb_status}</span></td>
                    <td>
                        <div class="inline-form compact-form">
                            <span class="badge ${whitelistClass}">${whitelistText}</span>
                            <button class="btn btn-outline btn-sm" onclick="window.monitor.toggleWhitelist('${server.ip}')">切换</button>
                        </div>
                    </td>
                    <td>${server.uptime || '-'}</td>
                    <td>${server.traffic_info || '-'}</td>
                    <td>${server.upload_info || '-'}</td>
                    <td>${server.download_info || '-'}</td>
                    <td>${this.renderThrottleDurationCell(throttleInfo)}</td>
                    <td>${server.monitor_time || '-'}</td>
                </tr>
            `;
        }).join('');
    }

    renderThrottleDurationCell(throttleInfo) {
        const tooltip = throttleInfo.tooltip || { start_time: '未知', end_time: '未知' };
        return `<span class="throttle-duration ${throttleInfo.status}" data-tooltip='${JSON.stringify(tooltip)}'>${throttleInfo.display}</span>`;
    }

    initializeTooltips() {
        const tableContainer = document.querySelector('.table-container');
        if (!tableContainer) return;
        tableContainer.addEventListener('mouseenter', (e) => {
            if (e.target.classList.contains('throttle-duration') && e.target.dataset.tooltip) {
                try {
                    const info = JSON.parse(e.target.dataset.tooltip);
                    this.tooltipManager.show(e.target, this.createTooltipContent(info.start_time, info.end_time));
                } catch (_) {}
            }
        }, true);
        tableContainer.addEventListener('mouseleave', (e) => {
            if (e.target.classList.contains('throttle-duration')) this.tooltipManager.hide();
        }, true);
        document.addEventListener('mouseover', (e) => {
            if (!e.target.closest('.throttle-duration') && !e.target.closest('.custom-tooltip')) this.tooltipManager.hide();
        });
    }

    createTooltipContent(startTime, endTime) {
        return `
            <div class="tooltip-content">
                <div class="tooltip-row"><span class="tooltip-label">限速开始时间</span><span class="tooltip-value">${startTime || '未知'}</span></div>
                <div class="tooltip-row"><span class="tooltip-label">限速结束时间</span><span class="tooltip-value">${endTime || '未知'}</span></div>
            </div>
        `;
    }

    async triggerRefresh() {
        try {
            const response = await fetch('/api/refresh', { method: 'POST', headers: { 'Content-Type': 'application/json' } });
            const data = await response.json();
            if (!data.success) throw new Error(data.message || '刷新失败');
            await new Promise(resolve => setTimeout(resolve, 1500));
            await this.loadServers();
            await this.loadStats();
            await this.loadWhitelist();
            this.showMessage('数据刷新成功', 'success');
        } catch (error) {
            this.showMessage(error.message || '刷新失败', 'error');
        }
    }

    startAutoRefresh() {
        this.refreshInterval = setInterval(() => {
            if (this.isAuthenticated) {
                this.loadServers(true);
                this.loadStats(true);
                this.loadWhitelist();
            }
        }, 60000);
    }

    async loadWhitelist() {
        try {
            const response = await fetch('/api/whitelist');
            const data = await response.json();
            if (data.success) this.renderWhitelistList(data.data || []);
        } catch (error) {
            console.error(error);
        }
    }

    renderWhitelistList(whitelist) {
        const container = document.getElementById('whitelist-list');
        if (!whitelist.length) {
            container.innerHTML = '<div class="empty-state">当前没有白名单 IP</div>';
            return;
        }
        container.innerHTML = whitelist.map(ip => `
            <div class="whitelist-item">
                <span class="whitelist-ip">${ip}</span>
                <button class="btn btn-destructive btn-sm" onclick="window.monitor.removeWhitelist('${ip}')">退出白名单</button>
            </div>
        `).join('');
    }

    async addWhitelistFromInput() {
        const input = document.getElementById('manual-whitelist-ip');
        const ip = input.value.trim();
        if (!ip) {
            this.showMessage('请输入要加入白名单的 IP', 'warning');
            return;
        }
        try {
            const response = await fetch('/api/whitelist/add', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ip })
            });
            const data = await response.json();
            if (data.success) {
                input.value = '';
                this.showMessage(data.message || '加入成功', 'success');
                await this.loadWhitelist();
                await this.loadServers();
            } else {
                this.showMessage(data.message || '加入失败', 'error');
            }
        } catch (error) {
            this.showMessage('加入白名单失败', 'error');
        }
    }

    async removeWhitelist(ip) {
        try {
            const response = await fetch('/api/whitelist/remove', {
                method: 'DELETE',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ip })
            });
            const data = await response.json();
            if (data.success) {
                this.showMessage(data.message || '退出成功', 'success');
                await this.loadWhitelist();
                await this.loadServers();
            } else {
                this.showMessage(data.message || '退出失败', 'error');
            }
        } catch (error) {
            this.showMessage('退出白名单失败', 'error');
        }
    }

    async toggleWhitelist(ip) {
        try {
            const response = await fetch('/api/whitelist/toggle', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ip })
            });
            const data = await response.json();
            if (data.success) {
                this.showMessage(data.message || '切换成功', 'success');
                await this.loadWhitelist();
                await this.loadServers();
            } else {
                this.showMessage(data.message || '切换失败', 'error');
            }
        } catch (error) {
            this.showMessage('切换白名单失败', 'error');
        }
    }

    showClearWhitelistConfirm() {
        this.showConfirmDialog('确认清空白名单', '此操作将清空所有白名单 IP，确定要继续吗？', () => this.clearWhitelist());
    }

    async clearWhitelist() {
        try {
            const response = await fetch('/api/whitelist/clear', { method: 'POST' });
            const data = await response.json();
            if (data.success) {
                this.showMessage(data.message || '白名单已清空', 'success');
                await this.loadWhitelist();
                await this.loadServers();
            } else {
                this.showMessage(data.message || '清空失败', 'error');
            }
        } catch (error) {
            this.showMessage('清空白名单失败', 'error');
        }
    }

    async loadConfig() {
        try {
            const response = await fetch('/api/config');
            const data = await response.json();
            if (response.status === 401) {
                this.updateAuthUI(false);
                return;
            }
            if (data.success) {
                this.configData = data.data || {};
                this.fillConfigForm(this.configData);
            } else {
                this.showMessage(data.message || '读取配置失败', 'error');
            }
        } catch (error) {
            this.showMessage('读取配置失败', 'error');
        }
    }

    fillConfigForm(config) {
        const monitoring = config.monitoring || {};
        const proxy = config.proxy || {};
        const notifications = config.notifications || {};
        const telegram = notifications.telegram || {};
        const iyuu = notifications.iyuu || {};
        const web = config.web || {};

        document.getElementById('monitoring-update-interval').value = monitoring.update_interval ?? 300;
        document.getElementById('monitoring-retry-interval').value = monitoring.retry_interval ?? 60;
        document.getElementById('monitoring-log-level').value = monitoring.log_level || 'INFO';
        document.getElementById('monitoring-auto-control').checked = !!monitoring.auto_control;

        document.getElementById('proxy-enabled').checked = !!proxy.enabled;
        document.getElementById('proxy-address').value = proxy.proxy_address || '';
        document.getElementById('proxy-username').value = proxy.proxy_username || '';
        document.getElementById('proxy-password').value = proxy.proxy_password || '';

        document.getElementById('telegram-enabled').checked = !!telegram.enabled;
        document.getElementById('telegram-bot-token').value = telegram.bot_token || '';
        document.getElementById('telegram-chat-id').value = telegram.chat_id || '';
        document.getElementById('iyuu-enabled').checked = !!iyuu.enabled;
        document.getElementById('iyuu-token').value = iyuu.token || '';

        document.getElementById('web-username').value = web.username || '';
        document.getElementById('web-password').value = web.password || '';
        document.getElementById('web-port').value = web.port ?? 4949;

        this.renderAccounts(config.accounts || []);
    }

    renderAccounts(accounts) {
        const container = document.getElementById('accounts-container');
        if (!accounts.length) {
            container.innerHTML = '<div class="empty-state">当前还没有账户，点“新增账户”开始。</div>';
            return;
        }
        container.innerHTML = accounts.map((account, accountIndex) => {
            const servers = account.servers || [];
            return `
                <div class="account-card">
                    <div class="account-header">
                        <div>
                            <h4>账户 ${accountIndex + 1}</h4>
                            <p class="text-sm text-muted-foreground">一个账户下可挂多台服务器</p>
                        </div>
                        <div class="flex gap-2 header-actions">
                            <button class="btn btn-outline btn-sm" onclick="window.monitor.addServer(${accountIndex})">新增服务器</button>
                            <button class="btn btn-destructive btn-sm" onclick="window.monitor.removeAccount(${accountIndex})">删除账户</button>
                        </div>
                    </div>
                    <div class="config-grid">
                        <div class="form-group">
                            <label class="form-label">账户名称</label>
                            <input class="form-control" data-path="accounts.${accountIndex}.name" value="${this.escapeHtml(account.name || '')}" />
                        </div>
                        <div class="form-group">
                            <label class="form-label">登录名</label>
                            <input class="form-control" data-path="accounts.${accountIndex}.api_credentials.loginname" value="${this.escapeHtml(account.api_credentials?.loginname || '')}" />
                        </div>
                        <div class="form-group">
                            <label class="form-label">登录密码</label>
                            <input class="form-control" data-path="accounts.${accountIndex}.api_credentials.password" value="${this.escapeHtml(account.api_credentials?.password || '')}" />
                        </div>
                    </div>
                    <div class="servers-stack">
                        ${servers.map((server, serverIndex) => this.renderServerCard(server, accountIndex, serverIndex)).join('')}
                    </div>
                </div>
            `;
        }).join('');
    }

    renderServerCard(server, accountIndex, serverIndex) {
        return `
            <div class="server-card">
                <div class="server-card-header">
                    <h5>服务器 ${serverIndex + 1}</h5>
                    <button class="btn btn-destructive btn-sm" onclick="window.monitor.removeServer(${accountIndex}, ${serverIndex})">删除服务器</button>
                </div>
                <div class="config-grid">
                    <div class="form-group"><label class="form-label">IP</label><input class="form-control" data-path="accounts.${accountIndex}.servers.${serverIndex}.ip" value="${this.escapeHtml(server.ip || '')}" /></div>
                    <div class="form-group"><label class="form-label">SSH 端口</label><input type="number" class="form-control" data-path="accounts.${accountIndex}.servers.${serverIndex}.ssh_port" value="${server.ssh_port ?? 22}" /></div>
                    <div class="form-group"><label class="form-label">SSH 用户名</label><input class="form-control" data-path="accounts.${accountIndex}.servers.${serverIndex}.ssh_username" value="${this.escapeHtml(server.ssh_username || '')}" /></div>
                    <div class="form-group"><label class="form-label">SSH 密码</label><input class="form-control" data-path="accounts.${accountIndex}.servers.${serverIndex}.ssh_password" value="${this.escapeHtml(server.ssh_password || '')}" /></div>
                    <div class="form-group"><label class="form-label">控制方式</label><select class="form-control" data-path="accounts.${accountIndex}.servers.${serverIndex}.control_type"><option value="systemd" ${server.control_type === 'systemd' ? 'selected' : ''}>systemd</option><option value="docker" ${server.control_type === 'docker' ? 'selected' : ''}>docker</option></select></div>
                    <div class="form-group span-2"><label class="form-label">控制目标</label><input class="form-control" data-path="accounts.${accountIndex}.servers.${serverIndex}.control_target" value="${this.escapeHtml(server.control_target || '')}" /></div>
                    <div class="form-group span-2"><label class="form-label">qB 地址</label><input class="form-control" data-path="accounts.${accountIndex}.servers.${serverIndex}.qb_url" value="${this.escapeHtml(server.qb_url || '')}" /></div>
                    <div class="form-group"><label class="form-label">qB 用户名</label><input class="form-control" data-path="accounts.${accountIndex}.servers.${serverIndex}.qb_username" value="${this.escapeHtml(server.qb_username || '')}" /></div>
                    <div class="form-group"><label class="form-label">qB 密码</label><input class="form-control" data-path="accounts.${accountIndex}.servers.${serverIndex}.qb_password" value="${this.escapeHtml(server.qb_password || '')}" /></div>
                    <div class="form-group span-2"><label class="form-label">排除分类（多个用英文逗号分隔）</label><input class="form-control" data-kind="array" data-path="accounts.${accountIndex}.servers.${serverIndex}.excluded_categories" value="${this.escapeHtml((server.excluded_categories || []).join(', '))}" /></div>
                    <div class="form-group span-2"><label class="form-label">路径映射（每行一条：容器路径=真实路径）</label><textarea class="form-control textarea-control" data-kind="mapping" data-path="accounts.${accountIndex}.servers.${serverIndex}.path_mapping">${this.escapeHtml(this.mappingToText(server.path_mapping || {}))}</textarea></div>
                </div>
            </div>
        `;
    }

    mappingToText(mapping) {
        return Object.entries(mapping || {}).map(([k, v]) => `${k}=${v}`).join('\n');
    }

    addAccount() {
        if (!this.configData) this.configData = {};
        if (!Array.isArray(this.configData.accounts)) this.configData.accounts = [];
        this.configData.accounts.push({
            name: '',
            api_credentials: { loginname: '', password: '' },
            servers: []
        });
        this.renderAccounts(this.configData.accounts);
    }

    removeAccount(index) {
        if (!this.configData?.accounts) return;
        this.configData.accounts.splice(index, 1);
        this.renderAccounts(this.configData.accounts);
    }

    addServer(accountIndex) {
        if (!this.configData?.accounts?.[accountIndex]) return;
        this.configData.accounts[accountIndex].servers.push({
            ip: '', ssh_port: 22, ssh_username: 'root', ssh_password: '', control_type: 'systemd', control_target: '', path_mapping: {}, qb_url: '', qb_username: '', qb_password: '', excluded_categories: []
        });
        this.renderAccounts(this.configData.accounts);
    }

    removeServer(accountIndex, serverIndex) {
        if (!this.configData?.accounts?.[accountIndex]?.servers) return;
        this.configData.accounts[accountIndex].servers.splice(serverIndex, 1);
        this.renderAccounts(this.configData.accounts);
    }

    collectConfigForm() {
        const config = JSON.parse(JSON.stringify(this.configData || {}));
        config.monitoring = {
            update_interval: Number(document.getElementById('monitoring-update-interval').value || 300),
            retry_interval: Number(document.getElementById('monitoring-retry-interval').value || 60),
            log_level: document.getElementById('monitoring-log-level').value || 'INFO',
            auto_control: document.getElementById('monitoring-auto-control').checked
        };
        config.proxy = {
            enabled: document.getElementById('proxy-enabled').checked,
            proxy_address: document.getElementById('proxy-address').value.trim(),
            proxy_username: document.getElementById('proxy-username').value.trim(),
            proxy_password: document.getElementById('proxy-password').value.trim()
        };
        config.notifications = {
            telegram: {
                enabled: document.getElementById('telegram-enabled').checked,
                bot_token: document.getElementById('telegram-bot-token').value.trim(),
                chat_id: document.getElementById('telegram-chat-id').value.trim()
            },
            iyuu: {
                enabled: document.getElementById('iyuu-enabled').checked,
                token: document.getElementById('iyuu-token').value.trim()
            }
        };
        config.web = {
            username: document.getElementById('web-username').value.trim(),
            password: document.getElementById('web-password').value.trim(),
            port: Number(document.getElementById('web-port').value || 4949)
        };
        config.accounts = Array.isArray(config.accounts) ? config.accounts : [];

        document.querySelectorAll('[data-path]').forEach(el => {
            const path = el.dataset.path;
            let value;
            if (el.type === 'checkbox') value = el.checked;
            else if (el.dataset.kind === 'array') value = el.value.split(',').map(v => v.trim()).filter(Boolean);
            else if (el.dataset.kind === 'mapping') value = this.textToMapping(el.value);
            else if (el.type === 'number') value = Number(el.value || 0);
            else value = el.value;
            this.setDeepValue(config, path, value);
        });

        return config;
    }

    textToMapping(text) {
        const lines = (text || '').split('\n').map(line => line.trim()).filter(Boolean);
        const mapping = {};
        lines.forEach(line => {
            const idx = line.indexOf('=');
            if (idx > 0) {
                const key = line.slice(0, idx).trim();
                const value = line.slice(idx + 1).trim();
                if (key) mapping[key] = value;
            }
        });
        return mapping;
    }

    setDeepValue(obj, path, value) {
        const parts = path.split('.');
        let current = obj;
        for (let i = 0; i < parts.length - 1; i++) {
            const part = parts[i];
            const nextPart = parts[i + 1];
            const index = Number(part);
            const isIndex = !Number.isNaN(index) && part.trim() !== '';
            if (isIndex) {
                if (!Array.isArray(current)) return;
                if (!current[index]) current[index] = /^\d+$/.test(nextPart) ? [] : {};
                current = current[index];
            } else {
                if (!(part in current)) current[part] = /^\d+$/.test(nextPart) ? [] : {};
                current = current[part];
            }
        }
        const last = parts[parts.length - 1];
        const lastIndex = Number(last);
        const lastIsIndex = !Number.isNaN(lastIndex) && last.trim() !== '';
        if (lastIsIndex && Array.isArray(current)) current[lastIndex] = value;
        else current[last] = value;
    }

    async saveConfig() {
        const config = this.collectConfigForm();
        try {
            const response = await fetch('/api/config', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(config)
            });
            const data = await response.json();
            if (data.success) {
                this.configData = config;
                this.showMessage(data.message || '配置保存成功', 'success');
                return true;
            }
            this.showMessage(data.message || '配置保存失败', 'error');
            return false;
        } catch (error) {
            this.showMessage('配置保存失败', 'error');
            return false;
        }
    }

    async reloadConfigRuntime() {
        const saved = await this.saveConfig();
        if (!saved) return;
        try {
            const response = await fetch('/api/config/reload', { method: 'POST', headers: { 'Content-Type': 'application/json' } });
            const data = await response.json();
            if (data.success) this.showMessage(data.message || '副本已重启', 'success');
            else this.showMessage(data.message || '副本重启失败', 'error');
        } catch (error) {
            this.showMessage('副本重启失败', 'error');
        }
    }

    showConfirmDialog(title, message, confirmCallback) {
        document.getElementById('confirm-title').textContent = title;
        document.getElementById('confirm-message').textContent = message;
        this.confirmedAction = confirmCallback;
        const modal = document.getElementById('confirmModal');
        modal.classList.remove('hidden');
        modal.style.display = 'flex';
    }

    executeConfirmedAction() {
        if (this.confirmedAction) this.confirmedAction();
        this.hideConfirmModal();
    }

    hideConfirmModal() {
        const modal = document.getElementById('confirmModal');
        modal.classList.add('hidden');
        modal.style.display = 'none';
        this.confirmedAction = null;
    }

    getServerStatusClass(status) {
        switch (status) {
            case 'RUNNING': return 'status-running';
            case 'SHUTOFF': return 'status-shutoff';
            case 'PAUSED': return 'status-paused';
            default: return 'status-unknown';
        }
    }

    getServerStatusText(status) {
        switch (status) {
            case 'RUNNING': return '运行中';
            case 'SHUTOFF': return '已关机';
            case 'PAUSED': return '已暂停';
            default: return '未知';
        }
    }

    getQbStatusClass(status = '') {
        if (status.includes('正常') || status.includes('运行')) return 'status-running';
        if (status.includes('关机') || status.includes('离线') || status.includes('停止')) return 'status-shutoff';
        return 'status-unknown';
    }

    escapeHtml(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    showMessage(message, type = 'info') {
        const messageDiv = document.createElement('div');
        messageDiv.className = `alert alert-${type}`;
        messageDiv.style.cssText = `
            position: fixed;
            top: 20px;
            right: 20px;
            z-index: 9999;
            padding: 12px 20px;
            border-radius: 6px;
            color: white;
            font-weight: 500;
            max-width: 360px;
            animation: slideInRight 0.3s ease-out;
        `;
        switch (type) {
            case 'success': messageDiv.style.backgroundColor = 'hsl(var(--success))'; break;
            case 'error': messageDiv.style.backgroundColor = 'hsl(var(--error))'; break;
            case 'warning': messageDiv.style.backgroundColor = 'hsl(var(--warning))'; messageDiv.style.color = 'hsl(var(--warning-foreground))'; break;
            default: messageDiv.style.backgroundColor = 'hsl(var(--primary))';
        }
        messageDiv.textContent = message;
        document.body.appendChild(messageDiv);
        setTimeout(() => {
            messageDiv.style.animation = 'slideOutRight 0.3s ease-in';
            setTimeout(() => messageDiv.remove(), 300);
        }, 3000);
    }

    destroy() {
        if (this.refreshInterval) clearInterval(this.refreshInterval);
    }
}

const style = document.createElement('style');
style.textContent = `
@keyframes slideInRight { from { transform: translateX(100%); opacity: 0; } to { transform: translateX(0); opacity: 1; } }
@keyframes slideOutRight { from { transform: translateX(0); opacity: 1; } to { transform: translateX(100%); opacity: 0; } }
`;
document.head.appendChild(style);

document.addEventListener('DOMContentLoaded', function() {
    window.monitor = new NetcupMonitor();
    window.monitor.init();
});

window.addEventListener('beforeunload', () => {
    if (window.monitor) window.monitor.destroy();
});
