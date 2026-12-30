# Robot Arm Harness v1.0 发布检查

## 发布范围

- 仅以完整包根目录作为独立仓库。轻量包和完整包 ZIP 可作为发布附件，另附 ZIP 校验值。私有过滤词、开发目录、原始验收日志、会议记录和其他项目留在本地。
- 两包均附 MIT `LICENSE`，版权行为 `Copyright (c) 2026 AtreideJZ`。发布前核对署名、许可和[第三方说明](THIRD_PARTY_NOTICES.md)。依赖由锁文件安装，包内不附虚拟环境、模型网格或字体文件。
- 保留根目录 `.gitattributes` 中的 `* -text`。冻结轨迹按字节核对。发生换行变化时，从已核验的原包恢复文件并重新检出，避免直接重算校验值掩盖损坏。

## 在干净目录检查

在完整包根目录、创建虚拟环境和输出之前运行。检查器允许根目录的 Git 元数据，其他额外文件会被拒绝。需要扫描个人标识时，可加 `--private-terms ../private-terms.txt`，文件使用 UTF-8，每行一个匹配词，始终置于仓库外。

```powershell
python -B -X utf8 delivery/public_check.py .
```

发布要求退出码为 0，`release_ready` 为 true。检查覆盖两份 SHA-256 清单、包内文件集合与哈希、冻结证据、文档链接、常见凭据和公开验收记录。通用扫描无法保证识别所有敏感信息。验收摘要与清单可以一同被替换，仍应通过可信渠道比对 ZIP 校验值。

## 重新打包时

1. 用 `python v1.py package --out out-package-01` 导出。新包不继承旧验收。在新完整包目录运行上述命令并加 `--preflight`，只做预检。
2. 在开发目录外对 Git 检出的副本按[复现指南](REPRODUCING.md)执行干净验收，检查禁读探针、测试、现场演示和完整复现。断网检查轻量包的交互和回放。
3. 从真实日志提取不含本机路径的 `validation/summary.json`。其中 `validated_package` 记录加入摘要之前的文件总数、字节和 `input_source_hashes.payload_digest_tree_sha256`。仅增加这份摘要并更新包清单。保留原始验收记录备查。
4. 再从最终 Git 索引检出副本，使用默认严格检查和 `python v1.py audit --out ../out-audit-01`。核对 ZIP 解压内容、校验值与仓库字节一致。
5. 确认汇报中分别说明 3.9 的原回合任务成功与 4.1 的重置验证后受控放置，保留随机组打平、失败反例和两个候选未联合验收的限制。
