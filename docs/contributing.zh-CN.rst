贡献指南
========

urllib3 是一个由社区维护的项目，我们乐于接受贡献。

如果你希望新增功能或修复 bug：

#. `查看已有 issue <https://github.com/urllib3/urllib3/issues>`_ ，或者新开一个
   issue，围绕某个功能想法或 bug 展开讨论。带 *Contributor Friendly* 标签的
   issue 适合还不太熟悉代码库的人。
#. 动手之前，先看看 `已有的 pull request <https://github.com/urllib3/urllib3/pulls>`_
   是否已经在处理同一个问题。我们鼓励你在已有的 pull request 和 issue 里提出
   反馈和建议。针对同一个 issue 的重复 pull request（包括不同的实现方案）会被
   直接拒绝、不予评审，除非维护者事先同意开一个替代的 pull request。
#. Fork `GitHub 上的 urllib3 仓库 <https://github.com/urllib3/urllib3>`_
   开始修改。
#. 写一个测试，证明这个 bug 已被修复，或这个功能按预期工作。
#. 用 ``nox -rs format`` 以 black 格式化你的改动，用 ``nox -rs lint``
   对你的改动做静态检查。
#. 添加一条 `changelog 记录
   <https://github.com/urllib3/urllib3/blob/main/changelog/README.rst>`__。
#. 提交 pull request，并持续跟进维护者，直到它被合并和发布。


搭建开发环境
------------

搭建开发环境只需要在机器上装好
`nox <https://nox.thea.codes/en/stable/index.html>`_ 就可以了::

  $ python -m pip install --user --upgrade nox


运行测试
--------

运行测试套件时，我们会用到一些外部依赖、多个解释器和代码覆盖率分析。
我们的 ``noxfile.py`` 已经帮你处理了其中大部分工作::

  $ nox --reuse-existing-virtualenvs --sessions test-3.12 test-pypy3.11
  [ Nox 会按需创建 virtualenv、安装指定依赖，并按顺序运行命令。]


注意，要让 nox 能测试不同的解释器，这些解释器必须先在 ``PATH`` 中。
可以像下面这样用 ``which`` 检查解释器是否在 ``PATH`` 里::


  $ which python3.12
  ~/.pyenv/versions/3.12.1/bin/python3.12

  $ which pypy3.11
  ~/.pyenv/versions/pypy3.11-7.3.22/bin/pypy3.11


另外还有一个 nox 命令可以运行我们的全部测试、覆盖多个 Python 版本::

  $ nox --reuse-existing-virtualenvs --sessions test

注意，代码覆盖率低于 100% 会被视为运行失败。部分平台专属的测试只会在对应
平台上运行。要确认代码在 urllib3 支持的所有平台上都能正常工作，可以运行
完整的 ``nox`` 套件::

  $ nox --reuse-existing-virtualenvs --sessions test
  [ Nox 会按需创建 virtualenv、安装指定依赖，并按顺序运行命令。]
  .......
  .......
  nox > Session test-3.10 was successful.
  nox > Session test-3.11 was successful.
  nox > Session test-3.12 was successful.
  nox > Session test-3.13 was successful.
  nox > Session test-3.14 was successful.
  nox > Session test-3.15 was successful.
  nox > Session test-pypy was successful.

我们的测试套件会随每个 pull request `在 GitHub Actions 上持续运行
<https://github.com/urllib3/urllib3/actions>`_。

要运行指定的测试，或者想跳过 nox 重建环境、快速重跑，可以这样做::

  $ nox --reuse-existing-virtualenvs --sessions test-3.13 -- pyTestArgument1 pyTestArgument2 pyTestArgumentN
  [ Nox 会创建 virtualenv、安装指定依赖，并按顺序运行命令。]
  nox > Running session test-3.13
  nox > Re-using existing virtual environment at .nox/test-3-13.
  .......
  .......
  nox > Session test-3.13 was successful.

``--`` 之后的参数都会原样传给 pytest。
要指定某个确切的测试用例，下面的写法同样有效：
``test/dir/module_name.py::TestClassName::test_method_name``
（例如：``test/with_dummyserver/test_https.py::TestHTTPS::test_simple``）。
下面这个参数也是传给 pytest 的合法例子：``-k test_method_name``。
在开发新测试用例时这些用法很有用，不必每改一次就重跑整个测试套件。
也可以为本地测试进一步给 pytest 加参数。

所有合法参数请查阅 `pytest 文档
<https://docs.pytest.org/en/stable/usage.html#stopping-after-the-first-or-n-failures>`_。

为你的贡献获得报酬
------------------

urllib3 在 `Open Collective 上有一笔资金池
<https://opencollective.com/urllib3#category-BUDGET>`_，团队用它为贡献者的工作
付酬。**那个人也可以是你！** 如果你完成了一个打了 `"💰 Bounty $X00" 标签
<https://github.com/urllib3/urllib3/issues?q=is%3Aopen+is%3Aissue+label%3A%22%F0%9F%92%B0+Bounty+%24100%22%2C%22%F0%9F%92%B0+Bounty+%24200%22%2C%22%F0%9F%92%B0+Bounty+%24300%22%2C%22%F0%9F%92%B0+Bounty+%24400%22%2C%22%F0%9F%92%B0+Bounty+%24500%22+no%3Aassignee>`_
的 issue 里的全部任务，你就有资格获得报酬。

- 请先确认你能 `从 Open Collective 领取开源工作的报酬
  <https://docs.opencollective.com/help/expenses-and-getting-paid/submitting-expenses>`_。
  注意你的雇佣合同和税务方面可能的限制。
- 如果某个 issue 在 GitHub 上已经被分配给某人，通常意味着对方已经取得实质性
  进展，赏金也会给他。如果你对赏金感兴趣，应该找那些还没有分配给任何人的
  issue。
- **不要"认领"issue，也不要问是否已经有人在做。** 把精力放在研究和推进 issue
  里的任务上。等你在某个 issue 的任务上取得相当进展后，我们可以把你的账号
  分配到这个 issue，避免其他人并行开工。
- 如果你被分配了某个 issue，但超过一周没有进展也没有更新，你将被取消分配，
  把机会让给别人。
- 完成一个 issue 你能拿到的金额写在标签里（$100、$200、$300 等）。
- 如果你对如何在 Open Collective 上开发票有疑问，
  `可以读一下他们的 FAQ
  <https://docs.opencollective.com/help/expenses-and-getting-paid/expenses>`_。
- 如果你有不在 issue 追踪列表里的提案，请开一个 issue 说明你的提案，
  我们的团队会讨论是否为你的提案付酬。
- 如果还有其他问题，可以通过 `urllib3 Discord 频道 <https://discord.gg/urllib3>`_
  或邮件联系维护者。
- 上面这些并非资金分配标准的穷尽清单。
  **是否发放报酬的最终决定权在维护者手中。**

这个计划本身是一次实验，如果你对流程有正面或负面的反馈，可以通过上面任一
渠道联系维护者。

请注意，这个计划不是"漏洞赏金"（bug bounty）计划，目前我们不会向 bug 或安全
漏洞的报告者发放资金。

在本地运行代理
--------------

如果你开发的功能涉及代理，可以直接用我们写好的脚本在本地跑一个代理。

在本地运行 HTTP 代理：

.. code-block:: bash

   $ python -m dummyserver.proxy

在本地运行 HTTPS 代理：

.. code-block:: bash

   $ python -m dummyserver.https_proxy

为文档做贡献
------------

你可以用 ``nox`` 在本地构建文档：

.. code-block:: bash

  $ nox -rs docs

撰写文档时请遵循以下约定：

- 较小的代码示例请使用顶层的 ``urllib3.request()`` 函数。稍复杂的示例才用
  PoolManager 等。
- 所有字符串使用双引号。（输出、声明等）
- 除方法与 url 外，其余参数一律使用关键字参数。
  （即 ``http.request("GET", "https://example.com", headers={...})`` ）
- 除非确实需要 HTTP，否则 URL 一律使用 HTTPS。
- 代码示例与变量命名规则：

  - ``PoolManager`` 实例应命名为 ``http``。（即
    ``http = urllib3.PoolManager(...)``）
  - ``ProxyManager`` 实例应命名为 ``proxy``。
  - ``ConnectionPool`` 实例应命名为 ``pool``。
  - ``Connection`` 实例应命名为 ``conn``。
  - ``HTTPResponse`` 实例应命名为 ``resp``。
  - 示例 URL 只能使用 ``example.com`` 或 ``httpbin.org``

- 代码片段里的注释应当有用；如果这段代码在做什么一目了然（比如解析 JSON、
  发起请求），这一段就可以不加注释。
- 注释应放在代码段上方而不是下方，例外是 print 语句：说明输出的注释放在
  print 下方。
- import 应当单独成段，与示例其余部分之间空一行。
- 尽可能减少 import。用 import urllib3 而不是 from urllib3 import X。
- import 的排序与 isort 类似，标准库在前，第三方库（如 urllib3）在后。
- 各段之间不需要像 isort 那样留空行。
- 加上 print 语句，并在其下方用注释给出输出（可以压缩）。
- 这样用户点复制按钮后，就能立刻看到脚本的运行结果。

发布版本
--------

任何贡献者都可以创建候选版本（release candidate）。

- 在 Discord 上宣布发布意图，看是否有人想加入临时的改动。
- 运行 ``towncrier build`` 用发布说明更新 ``CHANGES.rst``，并按需调整。
- 把改动提交到 ``release-X.Y.Z`` 分支。
- 创建 pull request，提交前在 URL 末尾追加
  ``&expand=1&template=release.md``，以便把我们的发布检查清单带进 PR 描述。
- 按检查清单逐项执行！
