"""Bilingual, non-executable search terms. They never become exact identifiers."""

import re
from types import MappingProxyType

from cairn.guided.words import hints, tokens
from cairn_navigation.repro import _GENERIC

# General Python and command-line vocabulary. Plain terms only, no evidence IDs,
# paths, sample answers or package-specific symbol maps.
_TERMS = """
分词|词法 tokenize token lexer
语法|句法 syntax grammar
终结符 terminal
表达式 expression expr
解析|剖析 parse parser
语句 statement
注释 comment
关键字|关键词 keyword
缩进 indent
空白 whitespace space
空行 blank line
换行 newline
列号 column
行号 line
引号 quote
转义 escape
制表符 tab
左右|两端 both
右侧 right
左侧 left
前缀 prefix
后缀 suffix
重名|同名 duplicate
大小写 case
忽略大小写 casefold
括号 bracket
匹配 match
空串 empty string
格式化 format
拼接 join
拆分 split
输入流 stream
缓冲 buffer
空值 null none
真假|布尔 boolean bool
十六进制 hex
小数点 decimal
小数 float
正负号 sign signed
负数 negative
非数字 nan
数值|数字 numeric number
编号 number
字节 byte bytes
偏移 offset
位置 position
长度 length len
字段 field
层级|嵌套 nested
扁平化 flatten
对象 object
实例 instance
反序列化 deserialize load
序列化 serialize dump
元数据 metadata
字典 dict
映射 mapping map
键名|键值|主键 key
取值 value
键冲突|重复键 duplicate key
重复值 duplicate value
覆盖 overwrite replace
反向|反转 reverse inverse
双向 inverse
交换 swap
索引 index
次序|顺序 order
排序 sort
比较 compare
迭代 iterate
哈希 hash
唯一 unique
逐个 iterate
插入 insert
新增 add
移除 remove
查表 lookup
缺省值 default
必需|必填 required
缺失|缺少 missing
未知 unknown
限制 limit
范围 range
边界 bound
最大 max
最小 min
相等 equal
校验 validate
兼容 compatibility
版本号 version
导出 export
导入 import
返回值 return
回调 callback
包装 wrap wrapper
装饰器 decorator
注册 register
释放 release
异常 exception
抛出 raise
警告 warning warn
超时 timeout
重试 retry
失败 fail
调度 dispatch
事件 event
触发 trigger
跟踪 trace
调试 debug
日志 log
日期 date
时区 timezone
时间 time
计时 timer
命名空间 namespace
上下文 context
配置 config
路径 path
临时 temporary temp
环境变量 environment env
缓存 cache
用户 user
权限 permission
系统 system
绝对 absolute
相对 relative
根目录 root
目录 directory dir
符号链接 symlink
文件夹 folder
操作系统 os
输出 output
命令行 cli
模式 mode
进程 process
启动 start
关闭 close
取消 cancel
"""
_TERMS_BY_PHRASE = MappingProxyType(
    {
        phrase: words
        for line in _TERMS.strip().splitlines()
        for names, words in (line.split(" ", 1),)
        for phrase in names.split("|")
    }
)
_PHRASE = re.compile("|".join(map(re.escape, sorted(_TERMS_BY_PHRASE, key=len, reverse=True))))
_WEAK = _GENERIC | tokens(
    "function return caller make new item first other line task change fix report result "
    "set get use add find read load print input write output arg args kwargs request response "
    "object instance module class python run open close local public source example method "
    "thing original simple real list map text message error ok check format test expected actual "
    "case temp general current key value id index target name code field string number length"
)


def aliases(text: str) -> str:
    existing = hints(text)
    words = (_TERMS_BY_PHRASE[t] for t in _PHRASE.findall(text))
    return " ".join(dict.fromkeys(" ".join((existing, *words)).split()))


def topics(text: str) -> frozenset[str]:
    return tokens(text + " " + aliases(text)) - _WEAK
