林爷，本包验证 N1/N2/S1 与完整继承行为。默认使用当前目录作为产品源码根，也可显式提供 --source-root。
完整入口：python reproduce_review.py --source-root "D:/产品工作树" --evidence-root "D:/尚不存在的新证据根"
最小入口：python reproduce_review.py --new-only --source-root "D:/产品工作树" --evidence-root "D:/尚不存在的新证据根"
仅单类：python run_new.py --source-root "D:/产品工作树" --evidence-root "D:/尚不存在的新证据根" --review-client stdio_client.py --only import-scope
--only 另支持 import-precedence、writer-cleanup、local-stages、repair-failures、startup-refusal。
可选 --test-python、--runtime-python、--halcon-root；固定机默认 .venv/.venv-runtime 与 HALCON 24.11.1.0。
真实 HALCON、全量和 stdio 串行。所有配置、TEMP、profile、cache 与执行证据落新证据根。
完整入口继承 29/14/16/31/7/17，旧 Runtime 两侧各 226passed/3failed/1skip 的真实exit1保持旧失败原义；Knowledge32/协议1及静态检查。
最小部分含 AB/BA 2、词法作用域/真歧义/可达链15、writer组合2、load_local6、退出探测与CLI3、普通run未启动拒绝1，共29项。
两项旧合法行序用例的断言已按官方和原生对照修正，原/新SHA与理由见 contract-corrections.json；其他旧断言保留。
writer反例只复制本任务Worker stdin并在finally关闭自有句柄；真实writer退出后，用原生句柄核实Worker/引擎前后存活及cleanup删除0。
owner更新失败保持未知保护；已登记Worker明确退出后另验可清理。N2自然发生率及algorithm_accuracy仍UNVERIFIED。
执行成功与真实算法正确分别披露。无Golden，保持algorithm_accuracy=UNVERIFIED。
验收后将本次恢复/生成的.py按精确来源、SHA、bytes清单归档回读，再检查普通文件/硬链接1/父链无reparse后逐项清理；保留全部目录与别名。
