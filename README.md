# Forja Nobre 3D — Precificação

Calculadora desktop em Python para estimar custos de peças impressas em 3D, com a identidade visual da Forja Nobre 3D. A interface mostra o custo total do lote, o custo por peça e a composição dos custos.

## Executar

Requer Python 3 com Tkinter disponível. No Windows, execute na pasta do projeto:

```powershell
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
- **Reserva para falhas:** 3% dos custos do lote, incluindo desgaste e manutenção.
- **Subtotal:** filamento + energia + desgaste e manutenção + gastos adicionais + embalagem + reserva para falhas.
- **Taxa adicional:** percentual aplicado ao subtotal.
- **Total por peça:** custo total do lote ÷ quantidade de peças.

O tempo, os gastos adicionais e o custo de embalagem são informados para o lote inteiro. A embalagem é opcional e, quando deixada em branco, vale R$ 0,00. A reserva para falhas e o desgaste/manutenção são calculados automaticamente.

O resumo do orçamento não usa barra de rolagem: custos total e unitário e lucros total e unitário aparecem em cartões lado a lado para economizar espaço.

As janelas para informar o nome da peça, confirmar a exclusão e avisar que o orçamento foi salvo usam o mesmo estilo e aparecem centralizadas sobre o aplicativo. O botão **Salvar orçamento** fica alinhado na parte inferior direita do resumo. Após salvar, o aplicativo permanece na aba atual; os orçamentos ficam disponíveis na aba **Orçamentos Salvos**, com os totais e a composição completa, inclusive depois de fechar o aplicativo. A tabela de orçamentos tem divisórias entre as células e mostra os itens sem estoque no final. Selecione um orçamento e use **Cadastrar venda** para informar a quantidade vendida e, opcionalmente, selecionar pelo nome o cliente cadastrado que realizou a compra. O aplicativo registra data, peça, cliente e valores na aba **Vendas**, atualiza o estoque do orçamento e impede vender mais peças do que as disponíveis. Na aba **Clientes**, use o botão **Histórico** ao lado do cadastro para consultar as compras vinculadas ao cliente. Para excluir uma venda, escolha se deseja devolver as peças ao estoque ou apenas apagar o registro. Selecione um orçamento e use o botão de imagem ao lado do título para adicionar uma imagem do produto; depois, o mesmo botão abre a imagem. Use **Trocar imagem** para selecionar outra imagem para o orçamento. O aplicativo mantém uma cópia da imagem na pasta de dados local.

Na aba **Controle de Filamento**, as quantidades podem ser fracionadas (por exemplo, `0,5`). Cada linha da tabela de filamentos disponíveis é pintada com a cor cadastrada e as células são separadas por bordas. Ao selecionar uma linha, sua tonalidade muda para destacá-la. Clicar fora das linhas e controles de filamento limpa a seleção e desabilita **Editar selecionado** e **Remover selecionado**. O botão **Editar selecionado**, à esquerda de **Remover selecionado**, carrega cor, marca e quantidade nos campos. Ao iniciar a edição, **Adicionar**, **Filamento gasto** e **Remover selecionado** ficam ocultos; **Salvar edição** aparece no local do botão **Adicionar**. Clique para aplicar as alterações e restaurar os botões. Informe uma cor comum em português, um nome aceito pelo Tk ou um código hexadecimal.

Na aba **Clientes**, cadastre nome completo, e-mail, telefone e aniversário. Ao sair do campo ou salvar, um telefone celular com DDD e 11 dígitos é formatado automaticamente, assim como a data digitada com ano de dois ou quatro dígitos. Os cadastros podem ser editados ou excluídos e ficam salvos localmente junto aos demais dados do aplicativo.

## Testes

```powershell
python -m unittest
```
