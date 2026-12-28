export ENV_NAME=node
export ENV_HOME=$PWD
export ENV_REPO=${ENV_REPO:-<MISSING>}
export ENV_VSCODE=Repositories.Kajal

. venv env        init
. venv vscode     init


. venv claude     init
. venv python     init 3.12
. venv node       init 24.23.0
