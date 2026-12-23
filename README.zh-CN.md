<h1 align="center">

![urllib3](https://github.com/urllib3/urllib3/raw/main/docs/_static/banner_github.svg)

</h1>

<p align="center">
  <a href="https://pypi.org/project/urllib3"><img alt="PyPI Version" src="https://img.shields.io/pypi/v/urllib3.svg?maxAge=86400" /></a>
  <a href="https://pypi.org/project/urllib3"><img alt="Python Versions" src="https://img.shields.io/pypi/pyversions/urllib3.svg?maxAge=86400" /></a>
  <a href="https://discord.gg/urllib3"><img alt="Join our Discord" src="https://img.shields.io/discord/756342717725933608?color=%237289da&label=discord" /></a>
  <a href="https://github.com/urllib3/urllib3/actions?query=workflow%3ACI"><img alt="Coverage Status" src="https://img.shields.io/badge/coverage-100%25-success" /></a>
  <a href="https://github.com/urllib3/urllib3/actions/workflows/ci.yml?query=branch%3Amain"><img alt="Build Status on GitHub" src="https://github.com/urllib3/urllib3/actions/workflows/ci.yml/badge.svg?branch:main&workflow:CI" /></a>
  <a href="https://urllib3.readthedocs.io"><img alt="Documentation Status" src="https://readthedocs.org/projects/urllib3/badge/?version=latest" /></a><br>
  <a href="https://deps.dev/pypi/urllib3"><img alt="OpenSSF Scorecard" src="https://api.securityscorecards.dev/projects/github.com/urllib3/urllib3/badge" /></a>
  <a href="https://slsa.dev"><img alt="SLSA 3" src="https://slsa.dev/images/gh-badge-level3.svg" /></a>
  <a href="https://bestpractices.coreinfrastructure.org/projects/6227"><img alt="CII Best Practices" src="https://bestpractices.coreinfrastructure.org/projects/6227/badge" /></a>
</p>

<p align="center"><a href="README.md">English</a> · <strong>简体中文</strong></p>

urllib3 是 Python 的一个功能强大、*易于使用*的 HTTP 客户端。
urllib3 带来了 Python 标准库所缺少的许多关键特性：

- 线程安全。
- 连接池。
- 客户端 SSL/TLS 验证。
- 带 multipart 编码的文件上传。
- 重试请求与处理 HTTP 重定向的辅助工具。
- 支持 gzip、deflate、brotli 与 zstd 编码。
- HTTP 与 SOCKS 代理支持。
- 100% 测试覆盖。

……以及更多特性，但最重要的是：我们的维护者拥有 15 年以上的 urllib3 维护记录，遵循最高的代码标准，并关注安全与稳定性。

[Python 生态的许多部分已经在使用 urllib3](https://urllib3.readthedocs.io/en/stable/#who-uses)，你也应该如此。


## 安装

urllib3 可以通过 [pip](https://pip.pypa.io) 安装：

```bash
$ python -m pip install urllib3
```

或者，你也可以从 [GitHub](https://github.com/urllib3/urllib3) 获取最新源码：

```bash
$ git clone https://github.com/urllib3/urllib3.git
$ cd urllib3
$ pip install .
```

## 入门

urllib3 易于使用：

```python3
>>> import urllib3
>>> resp = urllib3.request("GET", "http://httpbin.org/robots.txt")
>>> resp.status
200
>>> resp.data
b"User-agent: *\nDisallow: /deny\n"
```

urllib3 的用法与参考文档见 [urllib3.readthedocs.io](https://urllib3.readthedocs.io)。


## 社区

urllib3 有一个[社区 Discord 频道](https://discord.gg/urllib3)，用于提问和与其他贡献者协作。欢迎进来打个招呼 👋


## 贡献

urllib3 欢迎贡献。开始工作前请阅读我们的
[贡献文档](https://urllib3.readthedocs.io/en/latest/contributing.html)。

检查是否已有处理同一问题的 pull request，并在现有的 pull request 和 issue 中分享反馈与建议。重复的 pull request（包括替代方案）将被直接拒绝而不review，除非维护者事先批准开替代 pull request。


## 安全披露

要私密报告安全漏洞，请前往
[GitHub Security Advisories](https://github.com/urllib3/urllib3/security/advisories)
并选择 **Report a vulnerability**。

更多细节见仓库的
[Security Policy](https://urllib3.readthedocs.io/en/latest/security.html)。


## 维护者

认识一下我们自 2008 年以来的维护者：

- 现任 Lead：[@illia-v](https://github.com/illia-v) (Illia Volochii)
- [@sethmlarson](https://github.com/sethmlarson) (Seth M. Larson)
- [@pquentin](https://github.com/pquentin) (Quentin Pradet)
- [@theacodes](https://github.com/theacodes) (Thea Flowers)
- [@haikuginger](https://github.com/haikuginger) (Jess Shapiro)
- [@lukasa](https://github.com/lukasa) (Cory Benfield)
- [@sigmavirus24](https://github.com/sigmavirus24) (Ian Stapleton Cordasco)
- [@shazow](https://github.com/shazow) (Andrey Petrov)

👋


## 赞助

如果你的公司从本库受益，请考虑[赞助其开发](https://urllib3.readthedocs.io/en/latest/sponsors.html)。