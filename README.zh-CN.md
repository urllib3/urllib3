<h1 align="center">

![urllib3](https://github.com/urllib3/urllib3/raw/main/docs/_static/banner_github.svg)

</h1>

<p align="center">
  <a href="https://pypi.org/project/urllib3"><img alt="PyPI 版本" src="https://img.shields.io/pypi/v/urllib3.svg?maxAge=86400" /></a>
  <a href="https://pypi.org/project/urllib3"><img alt="Python 版本" src="https://img.shields.io/pypi/pyversions/urllib3.svg?maxAge=86400" /></a>
  <a href="https://discord.gg/urllib3"><img alt="加入我们的 Discord" src="https://img.shields.io/discord/756342717725933608?color=%237289da&label=discord" /></a>
  <a href="https://github.com/urllib3/urllib3/actions?query=workflow%3ACI"><img alt="覆盖率状态" src="https://img.shields.io/badge/coverage-100%25-success" /></a>
  <a href="https://github.com/urllib3/urllib3/actions/workflows/ci.yml?query=branch%3Amain"><img alt="GitHub 构建状态" src="https://github.com/urllib3/urllib3/actions/workflows/ci.yml/badge.svg?branch:main&workflow:CI" /></a>
  <a href="https://urllib3.readthedocs.io"><img alt="文档状态" src="https://readthedocs.org/projects/urllib3/badge/?version=latest" /></a><br>
  <a href="https://deps.dev/pypi/urllib3"><img alt="OpenSSF Scorecard" src="https://api.securityscorecards.dev/projects/github.com/urllib3/urllib3/badge" /></a>
  <a href="https://slsa.dev"><img alt="SLSA 3" src="https://slsa.dev/images/gh-badge-level3.svg" /></a>
  <a href="https://bestpractices.coreinfrastructure.org/projects/6227"><img alt="CII 最佳实践" src="https://bestpractices.coreinfrastructure.org/projects/6227/badge" /></a>
</p>

urllib3 是一个强大、*对用户友好*的 Python HTTP 客户端。
urllib3 带来了 Python 标准库所缺失的许多关键特性：

- 线程安全。
- 连接池。
- 客户端 SSL/TLS 校验。
- 带 multipart 编码的文件上传。
- 重试请求和处理 HTTP 重定向的辅助函数。
- 支持 gzip、deflate、brotli 和 zstd 编码。
- 支持 HTTP 和 SOCKS 代理。
- 100% 测试覆盖率。

……以及更多特性，但最重要的是：我们的维护者拥有 15 年以上维护 urllib3 的记录，遵循最高的代码标准，并关注安全与可靠性。

[Python 生态的许多部分已经在使用 urllib3](https://urllib3.readthedocs.io/en/stable/#who-uses)，你也应该如此。


## 安装

urllib3 可以用 [pip](https://pip.pypa.io) 安装：

```bash
$ python -m pip install urllib3
```

或者，你可以从 [GitHub](https://github.com/urllib3/urllib3) 获取最新源码：

```bash
$ git clone https://github.com/urllib3/urllib3.git
$ cd urllib3
$ pip install .
```

## 开始使用

urllib3 易于使用：

```python3
>>> import urllib3
>>> resp = urllib3.request("GET", "http://httpbin.org/robots.txt")
>>> resp.status
200
>>> resp.data
b"User-agent: *\nDisallow: /deny\n"
```

urllib3 的使用与参考文档在 [urllib3.readthedocs.io](https://urllib3.readthedocs.io)。


## 社区

urllib3 有一个[社区 Discord 频道](https://discord.gg/urllib3)，用于提问和与其他贡献者协作。欢迎来打个招呼 👋


## 贡献

urllib3 欢迎贡献。开始工作前请阅读我们的
[贡献文档](https://urllib3.readthedocs.io/en/latest/contributing.html)。

检查是否已有处理同一问题的 pull request，并在现有的 pull request 和 issue 中分享反馈与建议。重复的 pull request（包括替代方案）将被不予评审地拒绝，除非维护者事先批准开设替代 pull request。


## 安全披露

要私下报告安全漏洞，请前往
[GitHub Security Advisories](https://github.com/urllib3/urllib3/security/advisories)
并选择 **Report a vulnerability**。

更多细节见仓库的
[安全策略](https://urllib3.readthedocs.io/en/latest/security.html)。


## 维护者

认识一下自 2008 年以来的维护者：

- 当前负责人：[@illia-v](https://github.com/illia-v)（Illia Volochii）
- [@sethmlarson](https://github.com/sethmlarson)（Seth M. Larson）
- [@pquentin](https://github.com/pquentin)（Quentin Pradet）
- [@theacodes](https://github.com/theacodes)（Thea Flowers）
- [@haikuginger](https://github.com/haikuginger)（Jess Shapiro）
- [@lukasa](https://github.com/lukasa)（Cory Benfield）
- [@sigmavirus24](https://github.com/sigmavirus24)（Ian Stapleton Cordasco）
- [@shazow](https://github.com/shazow)（Andrey Petrov）

👋


## 赞助

如果你的公司从本库受益，请考虑[赞助其开发](https://urllib3.readthedocs.io/en/latest/sponsors.html)。