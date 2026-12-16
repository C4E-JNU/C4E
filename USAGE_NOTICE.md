# TruthCross / C4EAI — Usage Notice

Personal local application. TruthCross and the accompanying C4EAI agent are
installed and run on the user's own machine. The developer does not operate a
server that collects, stores, or receives users' personal information,
conversations, files, or credentials. There is no account registration and no
login requirement for local use.

License. This software is distributed under the MIT License. You may use,
modify, and distribute it, including for commercial purposes, subject to the
terms of that license.

No warranty. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO
EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES
OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE,
ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
DEALINGS IN THE SOFTWARE. The authors make no representation that the software
is error-free, secure, or suitable for any particular purpose.

No security sandbox. The software does NOT provide an operating-system-level
security sandbox. In particular, the "terminal" tool executes commands with
shell access directly on the machine where the backend runs, using the full
permissions of the user account that started it. A restricted code-execution
tool with static filtering is available, but it is not a security boundary and
may be disabled or bypassed. Users are solely responsible for the commands they
issue and must run the software only on machines and accounts whose contents
they are willing to expose to executed code.

Network exposure. The default local configuration binds to 127.0.0.1 and does
not require authentication. Do not expose the service to untrusted networks.
If you choose to make it accessible to other machines or to enable multi-user
sharing, you are responsible for enabling authentication (C4EAI_AUTH=1), setting
firewall rules, and restricting access. Do not place credentials, personal data,
or confidential manuscripts in an instance reachable by others.

Third-party services and credentials. Model API keys, database credentials, and
third-party tokens are supplied, stored, and paid for by the user. When you use
features that connect to external services (model APIs, Neo4j, MinerU, search,
or a user-configured shared library), the content you choose to send is handled
by those service providers under their own terms. The authors are not
responsible for any cost, data disclosure, or third-party term arising from
such configurations or use.

AI-generated content. Outputs are produced by large language models and may be
inaccurate, incomplete, or misleading. Verify all extracted values and claims
against the original sources before using them in any publication, decision, or
downstream analysis.

Limitation of liability. To the maximum extent permitted by law, the developer
and copyright holders shall not be liable for any claim, damage, loss, cost, or
other liability arising from, out of, or in connection with the software or its
use, including but not limited to data loss, unauthorized access, third-party
charges, reliance on generated outputs, or consequences of commands executed by
the user.

This notice complements, and does not replace, the MIT License in the repository.
