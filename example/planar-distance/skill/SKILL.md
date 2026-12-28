---
name: planar-distance
description: Compute the straight-line distance from two planar offsets in the same frame.
metadata: {"PhyAgentOS":{"always":false,"requires":{"runtime":["planar-distance"]}}}
---

# Planar distance

1. Use the cpu profile. Confirm that both offsets share a coordinate frame and convert them to metres. Ask for missing frame or unit information.
2. Read the geometry.distance context. Once ready, issue a Query with dx_m and dy_m.
3. Report distance_m in metres. For dx_m=3 and dy_m=4 the expected distance is 5 metres.
4. Report the valid range for out-of-range inputs. When the provider is offline, report its status and end the workflow.

## 平面距离

1. 使用 cpu 配置。确认两个偏移量来自同一坐标系，换算为米。坐标系或单位缺失时先向调用者核实。
2. 读取 geometry.distance 的 context，确认就绪后以 dx_m 和 dy_m 发起 Query。
3. 报告 distance_m 和单位。输入 dx_m=3、dy_m=4 时预期为 5 米。
4. 输入超出范围时说明允许的范围。服务离线时报告节点状态并结束。
