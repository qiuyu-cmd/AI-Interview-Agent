# 本地 OPA 服务自身的鉴权策略（system.authz）。
# 仅放行决策端点 POST /v1/data/interview/decision 与健康检查 GET /health。
package system.authz

default allow := false

allow if {
	input.method == "POST"
	input.path == ["v1", "data", "interview", "decision"]
}

allow if {
	input.method == "GET"
	input.path == ["health"]
}
