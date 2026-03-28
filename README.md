# nc-traffic-monitor-web

基于原版 nc-traffic-monitor 的 Web 改造版。

## 当前改造点

- 表单式配置中心
- 手动加入 / 退出白名单
- 账户与服务器可视化编辑
- 保存配置
- 保存并重启副本容器

## 目录说明

- 主程序入口：`main.py`
- Web 服务：`modules/web_server.py`
- 前端模板：`templates/index.html`
- 前端脚本：`static/js/app.js`
- 前端样式：`static/css/style.css`
- Docker 编排：`docker-compose.yml`
- 配置模板：`config.json.example`

## 使用方法

1. 复制配置模板：
   - `cp config.json.example config.json`
2. 按需修改 `config.json`
3. 启动：
   - `docker compose up -d --build`
4. 默认访问：
   - `http://服务器IP:4959`

## 注意

- `config.json` 包含敏感信息，不应提交到仓库
- `data/` 为运行期数据目录，不应提交到仓库
- 同一个 Telegram bot 只应由一个实例轮询
