# G3：真实业务主入口受保护干跑指南

目标：在真实运行环境（真实配置、已登录会话或真实测试沙箱）中，从**业务真实主入口函数**完整跑通提交流程（前置校验、提交检查点、界面交互、路由守卫与回执解析），仅在网络发出的最后一跳拦截外部公开写请求，并返回与实测抓包完全同构的模拟响应。

## 核心原则

- **直接复用通用干跑模板，严禁用纯 mock 冒充交付**：优先复用 [scripts/guarded_dry_run_template.py](../scripts/guarded_dry_run_template.py)（含 `create_realistic_media_assets`、`install_last_hop_guard`、`run_guarded_dry_run`）。若受环境限制未跑通真机 G2/G3，必须在交付报告首行显式标注「未跑真机 G2/G3」，禁止把离线单测全绿充当验收通过。
- **必须喂入真实载荷（含缺省与老数据兼容抽检）**：干跑数据必须包含真实本地配图与封面文件，禁止用空图片列表或不含图片语法的极简假正文蒙混过关；若为排障或历史内容回归，必须直接从真实数据库/日志抽取实际失败或缺省字段载荷复现，验证缺省兜底及 Checkpoint 前必填项拦截（防止被前端 toast 静默拒收后误落 `UNKNOWN`）。
- **必须走真实主入口，严禁手工跳步拼凑**：直接调用生产代码实际使用的顶层编排函数，不得手工单调某几个子方法（手工跳步会漏掉检查点切换、超时包装与路由守卫注册时机）。
- **只包最后一跳，不替守卫做决定**：在主入口启动前，仅对底层网络路由的最终放行出口（如 `context.route` 承接业务守卫的 `route.fallback()`）挂载拦截逻辑；只有请求顺利通过业务守卫自身校验后，才在最后一跳拦截并构造响应。
- **模拟响应必须照搬实测抓包**：响应状态码、JSON 层级、字段名与数据类型必须复制自探针抓包样本，严禁凭想象手写简化结构。
- **三重结果断言**：必须同时验证：① 最终外部提交请求确实到达最后一跳并被捕获；② 守卫全程未发生误拦中断（`blocked=False`）；③ 主入口最终返回预期成功状态（`outcome`）与有效回执编号（`reference`）。
- **先跑无副作用操作再跑受保护干跑**：若系统提供“保存草稿”或“预校验”模式（G2），先真跑一次验证线上返回解析，再跑正式提交的受保护干跑（G3）。

## 通用受保护干跑参考模板（Playwright 路由守卫场景）

```python
import json


async def run_guarded_entry(run_real_entry, GuardClass, is_final_submit, trace_response_sample):
    """在不修改生产代码的前提下，走真实业务主入口执行受保护干跑。"""
    original_route = GuardClass.route
    captured_urls = []

    async def spy_route(self, route):
        real_fallback = route.fallback

        async def guarded_fallback():
            # 能进入 fallback 说明业务守卫本身已放行该请求；此时仅拦截最终外部提交。
            if is_final_submit(route.request):
                captured_urls.append(route.request.url)
                await route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(trace_response_sample, ensure_ascii=False),
                )
                return
            await real_fallback()

        route.fallback = guarded_fallback
        await original_route(self, route)

    GuardClass.route = spy_route
    try:
        outcome = await run_real_entry()
    finally:
        GuardClass.route = original_route

    assert captured_urls, "最终提交请求未到达最后一跳（点击未生效或被前置守卫误拦）"
    assert outcome.ok and outcome.reference, f"回执解析未通过: {outcome}"
    return outcome
```

*(注：若是纯后端调用第三方 HTTP SDK 的项目，同理在 HTTP 客户端传输层 `httpx.MockTransport` 或 `Session.send` 最后一跳按抓包样本拦截写请求，其余业务编排、签名、序列化与响应解析全部走真实代码。)*

## 干跑失败快速排障表

| 失败现象 | 高频根因 |
| --- | --- |
| `captured_urls` 为空，且守卫标记了拦截中断 | 同接口多动作顺序覆盖，或提交检查点之前的初始化/自动保存写请求被守卫误杀 |
| `captured_urls` 为空，且守卫未发生拦截 | 最终提交动作未真正触发（按钮仍处于禁用态、被裁剪窗/下拉浮层遮挡、定位到了诱饵元素） |
| 请求已发出但等待回执超时 | 守卫监听的域名/路径与真实请求不一致、响应解析器不兼容线上结构，或 200 后页面立即跳转销毁 `response.body()` 缓存（需在确认 `write_forwarded` 后走目标页/只读列表回查兜底，见 G015） |
| 点击提交后页面直接报错提示异常 | 填写阶段的前置建档/自动保存请求被拦截，导致页面上下文缺少必要的草稿或会话标识 |
