# Forja Nobre 3D

Calculadora desktop em Python para estimar custos de peças impressas em 3D, com a identidade visual da Forja Nobre 3D. A interface mostra o custo total do lote, o custo por peça e a composição dos custos.

## Executar

Requer Python 3 com Tkinter disponível. Para incluir fotos nos PDFs, instale também o Pillow. Na pasta do projeto, execute:

```powershell
python -m pip install -r requirements.txt
python calculadora_precificacao.py
```

## Gerar executável para Windows

Com Python instalado, execute na pasta do projeto:

```powershell
.\build_exe.bat
```

O script instala o PyInstaller listado em `requirements-build.txt` e cria o executável independente em `dist\ForjaNobre3D.exe`, usando o ícone da logo Forja Nobre 3D (`ForjaNobre3D.ico`). O aplicativo pode ser aberto com duplo clique e não exibe uma janela de terminal.

## Instalar no Windows

Instale o Python e o Inno Setup 6 e execute:

```powershell
.\build_installer.bat
```

O instalador será criado em `dist\installer\ForjaNobre3D-Setup-<versão>.exe`, conforme o número em `VERSION`. Ele instala o aplicativo apenas para o usuário atual, sem exigir privilégios de administrador.

## Atualizações

No aplicativo, clique em **Verificar atualizações**. Se houver uma versão nova, o instalador é baixado, tem seu checksum SHA-256 verificado e, após sua confirmação, é executado.

Os dados permanecem em `%USERPROFILE%\.forja_nobre_3d`, fora da pasta de instalação; atualizar ou desinstalar o programa não remove essa pasta.

As releases são publicadas pelo GitHub Actions quando uma tag segue o formato `vMAJOR.MINOR.PATCH` e corresponde ao conteúdo de `VERSION`. Para publicar uma versão:

1. Atualize `VERSION` e envie a alteração para o repositório.
2. Crie e envie a tag correspondente, por exemplo:

   ```powershell
   $version = (Get-Content VERSION -Raw).Trim()
   git tag -a "v$version" -m "Release v$version"
   git push origin "v$version"
   ```

O workflow gera o instalador e o arquivo `.sha256` e os publica na release. O repositório precisa estar público para que o aplicativo instalado possa consultar e baixar as releases sem credenciais.

## Como o cálculo funciona

- **Filamento:** valor por kg × gramas utilizados ÷ 1.000.
- **Energia:** gasto por hora × tempo total de impressão.
- **Desgaste e manutenção:** R$ 1,00 por hora de impressão, proporcional aos minutos.
- **Reserva para falhas:** 10% dos custos do lote, incluindo desgaste e manutenção.
- **Subtotal:** filamento + energia + desgaste e manutenção + gastos adicionais + embalagem + reserva para falhas.
- **Taxa adicional:** percentual aplicado ao subtotal.
- **Total por peça:** custo total do lote ÷ quantidade de peças.

O tempo, os gastos adicionais e o custo de embalagem são informados para o lote inteiro. A embalagem é opcional e, quando deixada em branco, vale R$ 0,00. A reserva para falhas e o desgaste/manutenção são calculados automaticamente.

O resumo do orçamento não usa barra de rolagem: custos total e unitário e lucros total e unitário aparecem em cartões compactos, seguidos pela composição dos custos e pelo botão para salvar o orçamento.

Na aba **Precificação**, os cartões **Dados da impressão** e **Resumo do orçamento** ficam lado a lado. Os campos têm textos um pouco maiores e permanecem em duas colunas; os indicadores do resumo ficam em uma grade 2×2. A rolagem vertical aparece apenas se o conteúdo não couber na janela.

Na tabela **Vendas registradas**, as colunas se ajustam à largura disponível e não há barras de rolagem. Se todos os registros não couberem, são exibidas as vendas mais recentes e a quantidade de registros não visíveis é informada; os dados continuam salvos.

Na precificação, o lucro total considera todas as peças informadas no lote; a quantidade vendida é registrada posteriormente ao cadastrar vendas.

Na aba **Meus Gastos**, o total gasto aparece em cinza, no canto inferior esquerdo da lista, e soma os valores totais de todos os produtos cadastrados. Selecione um produto para usar **Editar produto selecionado** e alterar seus dados ou **Excluir produto selecionado** para removê-lo. Durante a edição, use **Cancelar edição** para descartar as alterações e limpar os campos; ao salvar, os campos também são limpos.

As tabelas **Clientes** e **Meus Gastos** exibem os registros em ordem alfabética pelo nome completo e pelo nome do produto, respectivamente.

Nas tabelas com rolagem, os cabeçalhos permanecem fixos enquanto os registros se deslocam.

No resumo completo dos orçamentos salvos, a composição dos custos se organiza em três colunas compactas para manter todos os itens visíveis sem barra de rolagem.

Na aba **Orçamentos Salvos**, a tabela reserva espaço para pelo menos uma linha visível, mesmo em janelas mais baixas.

As janelas para informar o nome da peça, confirmar a exclusão e avisar que o orçamento foi salvo usam o mesmo estilo e aparecem centralizadas sobre o aplicativo. Os botões de cálculo e de salvar orçamento descem em direção à parte inferior de seus cartões quando a janela é ampliada; **Salvar orçamento** fica alinhado à direita. Após salvar, o aplicativo permanece na aba atual; os orçamentos ficam disponíveis na aba **Orçamentos Salvos**, com os totais e a composição completa, inclusive depois de fechar o aplicativo. Selecione um orçamento e use **Editar orçamento** para restaurar os dados de precificação na aba **Precificação**; ao salvar, o mesmo orçamento é atualizado, mantendo seu identificador, imagem e vendas registradas. O estoque editado não pode ficar abaixo da quantidade já vendida. Orçamentos salvos antes do armazenamento dos campos originais não podem ser editados. A tabela de orçamentos tem divisórias entre as células e mostra os itens sem estoque no final. Use **Exportar PDF** para escolher quais produtos incluir no arquivo e gerar uma tabela com seus valores de venda por unidade; todos começam selecionados, e a escolha não depende dos filtros ou da seleção atual. Selecione um orçamento e use **Cadastrar venda** para informar a quantidade vendida, o valor real por unidade (inicialmente preenchido com o valor do orçamento) e, opcionalmente, selecionar pelo nome o cliente cadastrado que realizou a compra. O aplicativo registra data, peça, cliente e valores reais na aba **Vendas**, atualiza o estoque do orçamento e impede vender mais peças do que as disponíveis. Na aba **Vendas**, use **Faturamento** para consultar o lucro de um mês ou ano com vendas registradas; o cálculo subtrai o custo de produção das peças do valor vendido. O relatório anual mostra o detalhamento dos 12 meses e o total anual. Use **Exportar PDF** na janela do relatório para salvar os dados do período escolhido em PDF com a marca e o símbolo do aplicativo. Na aba **Clientes**, use o botão **Histórico** ao lado do cadastro para consultar as compras vinculadas ao cliente. Para excluir uma venda, escolha se deseja devolver as peças ao estoque ou apenas apagar o registro. Selecione um orçamento e use o botão de imagem ao lado do título para adicionar uma imagem do produto; depois, o mesmo botão abre a imagem. Use **Trocar imagem** para selecionar outra imagem para o orçamento. O aplicativo mantém uma cópia da imagem na pasta de dados local.

Ao salvar ou editar um orçamento, informe também as medidas no formato **Largura x Comprimento x Altura** (por exemplo, `10 x 20 x 30`). A unidade `cm` é exibida após cada medida na lista de orçamentos e em uma coluna própria no PDF da tabela de preços, com o cabeçalho **Medidas(Largura x Comprimento x Altura**. As peças que possuem foto cadastrada também aparecem no PDF, abaixo das informações da peça, em uma imagem de até 500 x 500, mantendo a proporção original.

Não é possível cadastrar duas peças com o mesmo nome. Se o nome já estiver cadastrado, escolha **Alterar peça da lista** para atualizar esse orçamento ou **Salvar com outro nome** para voltar ao formulário e informar outro nome. O aplicativo ignora diferenças entre maiúsculas e minúsculas ao verificar nomes repetidos.

Na aba **Controle de Filamento**, as quantidades podem ser fracionadas (por exemplo, `0,5`). A marca é selecionada em uma lista suspensa; escolha **Adicionar nova marca...** para cadastrar uma opção, que ficará disponível depois que o filamento for salvo. Cada linha da tabela de filamentos disponíveis é pintada com a cor cadastrada e as células são separadas por bordas. Ao selecionar uma linha, sua tonalidade muda para destacá-la. Clicar fora das linhas e controles de filamento limpa a seleção e desabilita **Editar filamento selecionado** e **Excluir filamento selecionado**. O botão **Editar filamento selecionado**, à esquerda de **Excluir filamento selecionado**, carrega cor, marca e quantidade nos campos. Ao iniciar a edição, **Adicionar**, **Filamento gasto** e **Excluir filamento selecionado** ficam ocultos; **Salvar edição** e **Cancelar edição** são exibidos. Cancele para descartar as alterações e limpar os campos, ou salve para aplicar as alterações e restaurar os botões. Informe uma cor comum em português, um nome aceito pelo Tk ou um código hexadecimal.
Os filamentos inativos ficam no fim da lista e não podem ser selecionados nem receber novos registros de gasto. Ao editar o cadastro e informar uma quantidade positiva, o filamento volta a ficar ativo. Os cabeçalhos Cor, Marca e Quantidade possuem filtros iguais aos usados nas outras tabelas do aplicativo.
As tabelas do aplicativo podem ser roladas com o scroll do mouse, inclusive a lista de histórico de compras.

Na aba **Clientes**, cadastre nome completo, e-mail, telefone e aniversário. Ao sair do campo ou salvar, um telefone celular com DDD e 11 dígitos é formatado automaticamente, assim como a data digitada com ano de dois ou quatro dígitos. Os cadastros podem ser alterados com **Editar cliente selecionado** e removidos com **Excluir cliente selecionado**; ficam salvos localmente junto aos demais dados do aplicativo.

## Testes

```powershell
python -m unittest
```
