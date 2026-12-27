"""Small offline software vocabulary. No project paths, prompt templates or record IDs."""

import re
from types import MappingProxyType

from ..history_index.terms import TERMS

# A concept may have a few surface forms in either language. Match long phrases first.
# Segmentation must never turn a query into an instruction, glob or executable string.
_GROUPS = """
影响 affect
别名 alias
祖先 ancestor
归档 archive
入参 argument
参数 argument param
评测产物|产物 artifact
赋值 assign
原子 atomic
基线 baseline
批次|批处理 batch
二进制 binary
绑定 bind
构造|构建 build
批量|批量操作 bulk
历史包|打包 bundle
日历 calendar
调用 call
规范|规范化 canonical
大小写 case
修改|变更|变化 change
判断|检查 check
签出 checkout
断点 checkpoint
汉字 chinese
选择 choose
每批|切分|一批 chunk
声明 claim
分类 classify
清理 clean reap
清空|清除 clear
终端 cli
闭包 closure
代码 code
收集 collect
多列|引用列|指定列 column
指令|命令 command
命令名 command name
比较 compare
补全 complete
配置文件 config file
连接 connection
调用方|使用者|调用者 consumer
内容 content
对照 contrast
控制 control
转换 convert transform
语料 corpus
行数 count
逗号分隔 csv
当前 current
游标 cursor
自定义 custom
当前目录 cwd
数据 data
日期 date
日期时间|时间戳 datetime
决定 decide
十进制 decimal
解码 decode
默认|缺省 default
默认值 default value
删除 delete remove unset
分隔符 delimiter
交付 delivery
依赖 dependency
详情 detail
字典 dict
摘要|哈希 digest hash
目录 directory
未提交 dirty
改动|变动 change
状态查询 status
本地 local
目录树 tree
批次号 batch id
持久化 persist
配置项 config option
禁用 disable
关闭 disable close
分发 dispatch
显示|展示 display
分发包 distribution
文档 document
草稿 draft
作用 effect
启用 enable
编码 encode
最后|末尾 end
环境变量|环境 environment
相等 equal
错误 error
错误处理 error handle
事件 event
证据 evidence
执行 execute
既有|已有 existing
退出码 exit status
扩展|扩展名 extension
故障 fault
字段 field
字段名 field name
命名管道 fifo
文件 file
文件名 filename
搜寻 find
查找 find lookup
指纹 fingerprint
展开 flatten
浮点数 float
外键 foreign key
格式|格式化 format
全文搜索|全文检索 fts
函数 function
缺口 gap
生成 generate
生成器 generator
地理几何|几何 geometry
获得|取得 get
处理 handle
交接|续接 handoff
命中 hit
钩子 hook
标识 id
身份 identity
包含 include
类型推断 infer type
初始化 initialize
传入 input
不区分大小写 insensitive
安装 install
整数 integer
交互 interactive
接口 interface
无效 invalid
笔记本|魔法命令|交互式笔记本 ipython magic
隔离 isolate
迭代器 iterator
作业 job
日志 journal
按键 key
标签 label
库函数 library
限制 limit
关联 link
列表 list
字面量 literal
加载 load
定位 locate
位置 location
定位符 locator
锁定 lock
超长 long
多对多 m2m
机器 machine
映射 map
标记 mark
匹配 match
合成|物化 materialize
最大 maximum
内存|记忆 memory
合并 merge blend
中间件 middleware
迁移 migrate
最小|最低|必跑 minimum
缺少|找不到 missing
权限 mode permission
模块 module
名称|命名 name
命名空间 namespace
嵌套 nested
下一步 next
偏移 offset
省略 omit
打开 open
操作 operation
选项 option
原文 original
覆盖|覆写 override
包入口|软件包|安装包 package
包名 package name
页面|页码 page
父目录|父级 parent
转交 pass
补丁 patch
管道 pipe fifo
计划 plan
插件 plugin
填充 populate
优先级 precedence
前缀 prefix
保留|保持 preserve
新旧|上一轮 previous
探针|探测 probe
进程 process
进度 progress
建议 proposal
发布|发版 publish release
查询 query
回收 reap
配方 recipe
引用 reference
刷新 refresh
正则|正则表达式 regex
注册 register
登记 registration
回归 regression
释放 release
去掉|去除 remove strip
移除 remove unset
改名|重命名 rename
渲染 render
回覆 reply
报告 report
仓库 repository
请求 request
常驻 resident
响应 response
还原 restore decode
结果 result
续传 resume
重试 retry
返回 return
复核|审核 review
重写 rewrite
回滚 rollback
根目录 root
路由 route
行记录 row
规则 rule
启动|运行 run
运行时 runtime
沙箱 sandbox
定时 schedule
结构 schema
作用域|范围 scope
分数 score
章节 section
选择器 selector
语义 semantic
序列化 serialize
会话 session
设置 set
一条 single
大小|长度 size
快照 snapshot
来源|源文件|源码|源代码 source
拆分 split
语句 sql
坐标系 srid
滞后|过期 stale
开始 start
静态 static
状态 status state
文本流|输入流|数据流 stream
结构化 structured
子命令 subcommand command
子进程 subprocess child
替代|代入 substitute
替换 substitute replace
支持 support
切换 switch
语法 syntax
表对象|关联表|数据表|建表 table
任务 task job
临时 temporary
测试 test
时间 time
词元 token
分词器 tokenizer
工具 tool
追踪|跟踪 trace
转移|流转 transition
触发器 trigger
截断 truncate
类型 type
未定义 undefined
卸载 uninstall
解包|解压 unpack
未运行 unrun
取消设置 unset
有效 valid
验证器 validator
变量 variable
校验|核验|检验|验证 verify
版本 version
视图 view
警告 warning
水位 watermark
知识页|知识库|知识库页面 wiki
工作树 working
工作区 workspace
包装 wrapper
"""
# Build once. Multi-character entries only, to avoid substring matches
# (e.g. "行" must not be inferred from "运行").
VOCAB = MappingProxyType(
    {
        **TERMS,
        **{
            k: " ".join(words)
            for entry in _GROUPS.strip().splitlines()
            for phrase, *words in [entry.split()]
            for k in phrase.split("|")
            if len(k) > 1
        },
    }
)
_PHRASES = re.compile("|".join(map(re.escape, sorted(VOCAB, key=len, reverse=True))))
_IDENT = re.compile(r"[A-Za-z_][a-zA-Z_0-9]*")
_CASE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|_+")
_STOP = frozenset(
    """
a an the is are to as this that these its can i how what which where when does do from and it
or by being only into in be of out about on use using for if their while has have been get all
self cls true false none str bool int dicts return pass will need after with at my whether
one who else before part any code python library here during through still should such
""".split()
)
_FORMS = """
activate activated active
advance advanced
affect affected
affinity affinities
apply applicable
approve approved
archive archives
argument arg args arguments
artifact artifacts
async asynchronous
attribute attributes
bind binding bindings bound
call called calls
case cases
change changed changes changing
check checked checking checks
choice choose
chunk chunks
cli terminal
close closed
column columns
command cmd commands subcommand subcommands
commit commits
compare comparison
config configuration configured
connect conn connection connections
consume consuming
consumer caller callers consumers
convert conversion converted converting
count counter
create created creates creation
database databases db
date dates
default defaults
definition define definitions
delete deletes deleting
deliver delivered delivery
depend dependencies dependency
detail details
directory cwd dir folder
disable disabled
display displayed
environment env
equal eq equality
evaluate evaluated evaluation
execute executed execution
export exported exports
extension extensions
fail failure
file files
filter filters
float floating
format formats formatting
function functions
generate generated generates
group grouped groups
handle handler handles handling
hint hints
hook hooks hookspec hookspecs
identifier id identifiers identity
implementation implement implemented
import imported imports
index indexed indexes
init initialization initialize initialized initializes
inspect inspection
install installed
iterate iteration iterator
key keys
load loaded loading
locale localization
locate location locator locators
lock locks
lookup lookups
map mapped mapping
match matched matches matching
maximum max maximize
memory memories
minimum min
module modules
move moved
name named names
normalize normalization normalized
option options
page pages
parameter param parameters params
parse parsed parser parsing
permission permissions
plugin plugins
position positions
prepare preparation
process processes
progress progressbar
publish publication published publishing
query queries
read reader reading
recipe recipes
record recorded records
recover recovery
reference referenced references
register registered
regression regressions
release releases
remove removal removes removing
rename renamed
render rendered
repository repo
request requests
restore restoring
result results
return returned returns
review reviewed
role roles
row rows
run running
schedule scheduled scheduling
scope scoped scopes
search retrieval retrieve retrieved
select selected
session sessions
set setting
source sources
split splits splitting
string strings
submit submission
symbol symbols
table tables
target targets
test tested tests
timezone timezones
trace tracer tracing
track tracker tracking
trigger triggers
type types
use usage uses
validate validation validator
value values
verify verification verified verifying
version versions
warn warning warnings
worker workers
write writing
"""
_ALIASES = MappingProxyType(
    {word: group.split()[0] for group in _FORMS.splitlines() for word in group.split()}
)


def hints(text: str) -> str:
    return " ".join(dict.fromkeys(w for k in _PHRASES.findall(text) for w in VOCAB[k].split()))


def tokens(text: str) -> frozenset[str]:
    # Command-line terminology and the components of familiar closed compounds.
    text = re.sub(r"(?i)\bcommand[ -]line\b", " cli ", text)
    text = re.sub(r"(?i)\b(install|uninstall)ation\b", r" \1 ", text)
    out = set()
    for word in _IDENT.findall(text):
        for part in (word, *_CASE.split(word)):
            key = part.casefold().strip("_")
            if key not in _STOP and len(key) > 1:
                out.add(_ALIASES.get(key, key))
                for prefix in ("parse", "load", "get", "set", "read", "write"):
                    if key.startswith(prefix) and key[len(prefix) :] in {
                        "date",
                        "datetime",
                        "time",
                        "file",
                        "line",
                        "value",
                        "key",
                        "env",
                    }:
                        out.update((prefix, key[len(prefix) :]))
                        break
    return frozenset(out)
