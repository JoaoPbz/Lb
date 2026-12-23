from decimal import Decimal

from django.test import TestCase

from core.models import Compra, ItemProva, Pagamento, Produto, Venda
from core.repositories import ProdutoRepository, ProvaRepository
from core.services import (
    ClienteService, CompraService, ProvaService, RegraNegocioError, RelatorioService, VendaService, ler_decimal,
)
from core.templatetags.filtros import moeda

from . import fabricas
from .fabricas import HOJE


class LeituraDeValoresTest(TestCase):

    def test_aceita_ponto_ou_virgula_decimal(self):
        self.assertEqual(ler_decimal('59.90', 'x'), Decimal('59.90'))
        self.assertEqual(ler_decimal('1.234,50', 'x'), Decimal('1234.50'))

    def test_rejeita_negativo_e_texto(self):
        for valor in ['-1', 'abc', '', None, 'NaN']:
            with self.assertRaises(RegraNegocioError):
                ler_decimal(valor, 'x')

    def test_filtro_moeda(self):
        self.assertEqual(moeda(Decimal('1234.5')), '1.234,50')
        self.assertEqual(moeda(Decimal('59.9')), '59,90')
        self.assertEqual(moeda(''), '')


class VendaServiceTest(TestCase):

    def setUp(self):
        self.cliente = fabricas.cliente()
        self.blusa = fabricas.produto(venda='59.90', estoque=3)
        self.casaco = fabricas.produto(codigo='200', nome='Casaco', venda='1234.50', custo='600.00', estoque=1)

    def criar(self, quantidades, forma='fiado', desconto=0):
        return VendaService.criar(self.cliente.id, HOJE.isoformat(), forma, desconto, quantidades)

    def test_total_calculado_no_servidor_com_centavos(self):
        venda = self.criar({self.blusa.id: 1, self.casaco.id: 1})
        self.assertEqual(venda.total, Decimal('1294.40'))

    def test_desconto_a_vista_e_arredondamento(self):
        venda = self.criar({self.blusa.id: 1}, forma='avista', desconto=10)
        self.assertEqual(venda.total, Decimal('53.91'))

    def test_fiado_ignora_desconto(self):
        venda = self.criar({self.blusa.id: 1}, forma='fiado', desconto=10)
        self.assertEqual(venda.desconto_percentual, 0)
        self.assertEqual(venda.total, Decimal('59.90'))

    def test_cartao_ja_nasce_quitado_e_sem_desconto(self):
        venda = self.criar({self.blusa.id: 1}, forma='cartao', desconto=10)
        self.assertEqual(venda.desconto_percentual, 0)
        self.assertEqual(venda.total, Decimal('59.90'))
        self.assertEqual(VendaService.calcular_saldo_devedor(venda), 0)
        self.assertEqual(venda.get_forma_pagamento_display(), 'Cartão')

    def test_a_prazo_continua_salvo_como_fiado(self):
        venda = self.criar({self.blusa.id: 1})
        self.assertEqual(venda.forma_pagamento, 'fiado')
        self.assertEqual(venda.get_forma_pagamento_display(), 'A Prazo')

    def test_desconto_fora_das_opcoes_e_rejeitado(self):
        with self.assertRaises(RegraNegocioError):
            self.criar({self.blusa.id: 1}, forma='avista', desconto=50)

    def test_a_vista_ja_nasce_quitada(self):
        venda = self.criar({self.blusa.id: 1}, forma='avista')
        self.assertEqual(VendaService.calcular_saldo_devedor(venda), 0)

    def test_quantidade_maior_que_um_baixa_estoque(self):
        venda = self.criar({self.blusa.id: 2})
        self.blusa.refresh_from_db()
        self.assertEqual(self.blusa.quantidade_estoque, 1)
        self.assertEqual(venda.total, Decimal('119.80'))
        self.assertEqual(venda.itens.get().custo_unitario, Decimal('30.00'))

    def test_nao_vende_mais_que_o_estoque(self):
        with self.assertRaisesMessage(RegraNegocioError, 'Estoque insuficiente'):
            self.criar({self.casaco.id: 2})
        self.assertFalse(Venda.objects.exists())

    def test_nao_vende_peca_reservada_em_prova(self):
        ProvaService.criar(self.cliente.id, HOJE.isoformat(), '', {self.casaco.id: 1})
        with self.assertRaisesMessage(RegraNegocioError, 'Estoque insuficiente'):
            self.criar({self.casaco.id: 1})

    def test_venda_sem_produtos_e_rejeitada(self):
        with self.assertRaises(RegraNegocioError):
            self.criar({})

    def test_produto_inativo_nao_pode_ser_vendido(self):
        inativo = fabricas.produto(codigo='300', ativo=False)
        with self.assertRaises(RegraNegocioError):
            self.criar({inativo.id: 1})

    def test_pagamentos_parciais_e_limite_do_saldo(self):
        venda = self.criar({self.blusa.id: 1})
        VendaService.registrar_pagamento(venda, HOJE.isoformat(), '20.00')
        self.assertEqual(VendaService.calcular_saldo_devedor(venda), Decimal('39.90'))
        with self.assertRaisesMessage(RegraNegocioError, 'maior que o saldo'):
            VendaService.registrar_pagamento(venda, HOJE.isoformat(), '40.00')
        with self.assertRaises(RegraNegocioError):
            VendaService.registrar_pagamento(venda, HOJE.isoformat(), '0')
        VendaService.registrar_pagamento(venda, HOJE.isoformat(), '39.90')
        self.assertEqual(VendaService.calcular_saldo_devedor(venda), 0)

    def test_excluir_venda_devolve_estoque(self):
        venda = self.criar({self.blusa.id: 2}, forma='avista')
        VendaService.excluir(venda)
        self.blusa.refresh_from_db()
        self.assertEqual(self.blusa.quantidade_estoque, 3)
        self.assertFalse(Pagamento.objects.exists())


class ProvaServiceTest(TestCase):

    def setUp(self):
        self.cliente = fabricas.cliente()
        self.blusa = fabricas.produto(venda='59.90', custo='30.00')
        self.saia = fabricas.produto(codigo='200', nome='Saia', venda='80.00', custo='40.00')
        self.prova = ProvaService.criar(self.cliente.id, HOJE.isoformat(), '', {self.blusa.id: 1, self.saia.id: 1})

    def item(self, produto):
        return self.prova.itens.get(produto=produto)

    def test_prova_reserva_as_pecas(self):
        self.assertFalse(ProdutoRepository.disponiveis().exists())
        with self.assertRaisesMessage(RegraNegocioError, 'não tem peças suficientes'):
            ProvaService.criar(fabricas.cliente('Ana').id, HOJE.isoformat(), '', {self.blusa.id: 1})

    def test_devolvida_libera_reserva_sem_criar_venda(self):
        venda = ProvaService.resolver(self.prova, {}, 'fiado', 0)
        self.prova.refresh_from_db()
        self.assertIsNone(venda)
        self.assertEqual(self.prova.status, 'devolvida')
        self.assertFalse(Venda.objects.exists())
        self.assertEqual(ProdutoRepository.disponiveis().count(), 2)
        self.assertEqual(set(self.prova.itens.values_list('resultado', flat=True)), {'devolvido'})

    def test_conversao_parcial(self):
        venda = ProvaService.resolver(self.prova, {self.blusa.id: 1}, 'fiado', 0, HOJE.isoformat())
        self.prova.refresh_from_db()
        self.assertEqual(self.prova.status, 'convertida')
        self.assertEqual(venda.prova, self.prova)
        self.assertEqual(venda.origem, 'prova')
        self.assertEqual(venda.total, Decimal('59.90'))
        self.assertEqual(self.item(self.blusa).resultado, 'vendido')
        self.assertEqual(self.item(self.saia).resultado, 'devolvido')
        self.blusa.refresh_from_db()
        self.saia.refresh_from_db()
        self.assertEqual((self.blusa.quantidade_estoque, self.saia.quantidade_estoque), (0, 1))

    def test_conversao_a_vista_fica_quitada(self):
        venda = ProvaService.resolver(self.prova, {self.blusa.id: 1, self.saia.id: 1}, 'avista', 10, HOJE.isoformat())
        self.assertEqual(venda.total, Decimal('125.91'))
        self.assertEqual(VendaService.calcular_saldo_devedor(venda), 0)

    def test_nao_resolve_duas_vezes(self):
        ProvaService.resolver(self.prova, {}, 'fiado', 0)
        with self.assertRaisesMessage(RegraNegocioError, 'já foi resolvida'):
            ProvaService.resolver(self.prova, {}, 'fiado', 0)

    def test_erro_na_venda_nao_deixa_prova_pela_metade(self):
        with self.assertRaises(RegraNegocioError):
            ProvaService.resolver(self.prova, {self.blusa.id: 1}, 'pix', 0)
        self.prova.refresh_from_db()
        self.assertEqual(self.prova.status, 'em_prova')
        self.assertFalse(ItemProva.objects.exclude(resultado='pendente').exists())

    def test_excluir_venda_da_prova_reabre_a_prova(self):
        venda = ProvaService.resolver(self.prova, {self.blusa.id: 1}, 'fiado', 0)
        VendaService.excluir(venda)
        self.prova.refresh_from_db()
        self.assertEqual(self.prova.status, 'em_prova')
        self.assertEqual(self.item(self.blusa).resultado, 'pendente')
        self.assertEqual(self.item(self.saia).resultado, 'devolvido')
        self.blusa.refresh_from_db()
        self.assertEqual(self.blusa.quantidade_estoque, 1)

    def test_devolucao_antes_da_saida_e_rejeitada(self):
        with self.assertRaises(RegraNegocioError):
            ProvaService.criar(self.cliente.id, '2026-11-12', '2026-11-01', {fabricas.produto(codigo='9').id: 1})


class ProvaComQuantidadeTest(TestCase):

    def setUp(self):
        self.cliente = fabricas.cliente()
        self.calca = fabricas.produto(codigo='300', nome='Calça', venda='100.00', custo='50.00', estoque=5)
        self.prova = ProvaService.criar(self.cliente.id, HOJE.isoformat(), '', {self.calca.id: 3})

    def disponivel(self):
        return ProdutoRepository.ativos().get(id=self.calca.id).disponivel

    def test_varias_pecas_do_mesmo_produto_ficam_reservadas(self):
        self.assertEqual(self.prova.itens.count(), 3)
        self.assertEqual(self.disponivel(), 2)
        with self.assertRaisesMessage(RegraNegocioError, 'disponível 2'):
            ProvaService.criar(self.cliente.id, HOJE.isoformat(), '', {self.calca.id: 3})

    def test_cliente_fica_com_parte_das_pecas_do_mesmo_produto(self):
        venda = ProvaService.resolver(self.prova, {self.calca.id: '2'}, 'fiado', 0, HOJE.isoformat())
        self.assertEqual(venda.itens.get().quantidade, 2)
        self.assertEqual(venda.total, Decimal('200.00'))
        resultados = sorted(self.prova.itens.values_list('resultado', flat=True))
        self.assertEqual(resultados, ['devolvido', 'vendido', 'vendido'])
        self.calca.refresh_from_db()
        self.assertEqual(self.calca.quantidade_estoque, 3)
        self.assertEqual(self.disponivel(), 3)

    def test_nao_vende_mais_pecas_do_que_estao_com_a_cliente(self):
        with self.assertRaisesMessage(RegraNegocioError, 'só está com 3 peça(s)'):
            ProvaService.resolver(self.prova, {self.calca.id: 4}, 'fiado', 0)
        self.assertFalse(Venda.objects.exists())

    def test_quantidade_zero_conta_como_devolvida(self):
        venda = ProvaService.resolver(self.prova, {self.calca.id: '0'}, 'fiado', 0)
        self.assertIsNone(venda)
        self.prova.refresh_from_db()
        self.assertEqual(self.prova.status, 'devolvida')
        self.assertEqual(self.disponivel(), 5)

    def test_agrupamento_por_produto(self):
        ProvaService.resolver(self.prova, {self.calca.id: 1}, 'fiado', 0)
        (grupo,) = ProvaRepository.itens_agrupados(self.prova)
        self.assertEqual((grupo['total'], grupo['pendentes'], grupo['vendidos'], grupo['devolvidos']), (3, 0, 1, 2))
        self.assertEqual(grupo['produto'], self.calca)


class CompraServiceTest(TestCase):

    def item(self, **extra):
        base = {'codigo_marca': '100', 'nome': 'Blusa', 'tamanho': 'M', 'cor': 'Azul',
                'preco_custo': '30.00', 'preco_venda': '59.90', 'quantidade': '2'}
        return {**base, **extra}

    def test_cadastra_produtos_e_total(self):
        compra = CompraService.registrar(HOJE.isoformat(), '', [self.item(), self.item(codigo_marca='200')])
        self.assertEqual(compra.valor_total, Decimal('120.00'))
        self.assertEqual(Produto.objects.count(), 2)

    def test_recompra_soma_estoque_atualiza_precos_e_reativa(self):
        existente = fabricas.produto(codigo='100', cor='Azul', estoque=1, ativo=False)
        CompraService.registrar(HOJE.isoformat(), '', [self.item(cor='azul', preco_venda='65.00')])
        existente.refresh_from_db()
        self.assertEqual(Produto.objects.count(), 1)
        self.assertEqual(existente.quantidade_estoque, 3)
        self.assertEqual(existente.preco_venda, Decimal('65.00'))
        self.assertTrue(existente.ativo)

    def test_mesmo_produto_repetido_na_mesma_compra(self):
        CompraService.registrar(HOJE.isoformat(), '', [self.item(), self.item(quantidade='3')])
        self.assertEqual(Produto.objects.get().quantidade_estoque, 5)

    def test_item_invalido_nao_deixa_compra_orfa(self):
        with self.assertRaises(RegraNegocioError):
            CompraService.registrar(HOJE.isoformat(), '', [self.item(), self.item(quantidade='0')])
        self.assertFalse(Compra.objects.exists())
        self.assertFalse(Produto.objects.exists())

    def test_envio_duplo_simultaneo_vira_mensagem_e_nao_grava(self):
        # Simula o outro envio gravando o produto entre a busca e o cadastro (clique duplo em Salvar)
        from unittest.mock import patch
        fabricas.produto(codigo='100', cor='Azul', estoque=2)
        with patch.object(ProdutoRepository, 'buscar_por_sku', return_value=None):
            with self.assertRaisesMessage(RegraNegocioError, 'enviada duas vezes'):
                CompraService.registrar(HOJE.isoformat(), '', [self.item(codigo_marca='200'), self.item()])
        self.assertFalse(Compra.objects.exists())
        self.assertEqual(Produto.objects.get().quantidade_estoque, 2)


class ClienteERelatorioTest(TestCase):

    def setUp(self):
        self.cliente = fabricas.cliente()
        self.blusa = fabricas.produto(venda='100.00', custo='40.00', estoque=5)

    def test_saldo_e_total_do_ano(self):
        venda = VendaService.criar(self.cliente.id, '2026-03-01', 'fiado', 0, {self.blusa.id: 2})
        VendaService.registrar_pagamento(venda, '2026-03-10', '50')
        VendaService.criar(self.cliente.id, '2025-12-01', 'avista', 0, {self.blusa.id: 1})
        self.assertEqual(ClienteService.calcular_saldo_devedor(self.cliente), Decimal('150.00'))
        self.assertEqual(ClienteService.calcular_total_ano(self.cliente, 2026), Decimal('200.00'))

    def test_cliente_com_venda_nao_pode_ser_excluido(self):
        VendaService.criar(self.cliente.id, HOJE.isoformat(), 'fiado', 0, {self.blusa.id: 1})
        with self.assertRaises(RegraNegocioError):
            ClienteService.excluir(self.cliente)

    def test_resumo_mensal_separa_competencia_e_caixa(self):
        CompraService.registrar('2026-03-01', '', [{
            'codigo_marca': '9', 'nome': 'Calça', 'tamanho': 'P', 'cor': 'Preta',
            'preco_custo': '50', 'preco_venda': '90', 'quantidade': '4'}])
        fiado = VendaService.criar(self.cliente.id, '2026-03-05', 'fiado', 0, {self.blusa.id: 2})
        VendaService.criar(self.cliente.id, '2026-03-06', 'avista', 10, {self.blusa.id: 1})
        VendaService.registrar_pagamento(fiado, '2026-04-02', '80')
        from core.models import Despesa
        Despesa.objects.create(descricao='MEI', valor=Decimal('75.00'), data='2026-03-20')

        marco = RelatorioService.calcular_resumo_mensal(3, 2026)
        self.assertEqual(marco['faturamento'], Decimal('290.00'))
        self.assertEqual(marco['cmv'], Decimal('120.00'))
        self.assertEqual(marco['lucro_bruto'], Decimal('170.00'))
        self.assertEqual(marco['lucro_liquido'], Decimal('95.00'))
        self.assertEqual(marco['recebido'], Decimal('90.00'))
        self.assertEqual(marco['total_compras'], Decimal('200.00'))
        self.assertEqual(marco['saldo_caixa'], Decimal('-185.00'))
        self.assertEqual(marco['a_receber'], Decimal('120.00'))

        abril = RelatorioService.calcular_resumo_mensal(4, 2026)
        self.assertEqual(abril['faturamento'], 0)
        self.assertEqual(abril['recebido'], Decimal('80.00'))


class ConferirDuplicadosTest(TestCase):

    def conferir(self):
        from io import StringIO
        from django.core.management import call_command
        saida = StringIO()
        call_command('conferir_duplicados', stdout=saida)
        return saida.getvalue()

    def test_aponta_venda_e_pagamento_gravados_em_dobro(self):
        cliente = fabricas.cliente()
        produto = fabricas.produto(estoque=5)
        self.assertIn('Nenhum registro duplicado', self.conferir())

        venda = VendaService.criar(cliente.id, HOJE.isoformat(), 'fiado', 0, {produto.id: 1})
        VendaService.criar(cliente.id, HOJE.isoformat(), 'avista', 0, {produto.id: 1})  # forma diferente: não é duplicada
        dobrada = VendaService.criar(cliente.id, HOJE.isoformat(), 'avista', 0, {produto.id: 1})
        VendaService.registrar_pagamento(venda, HOJE.isoformat(), '10')
        VendaService.registrar_pagamento(venda, HOJE.isoformat(), '10')
        texto = self.conferir()
        self.assertIn('2 possível(is) duplicado(s)', texto)
        self.assertIn(f'nº {dobrada.id - 1} e nº {dobrada.id}', texto)
        self.assertIn('Pagamento de Maria', texto)

    def test_mesmo_valor_com_conteudo_diferente_nao_e_duplicado(self):
        # Casos reais: dois pacotes diferentes do fornecedor com o mesmo custo, e duas peças
        # diferentes de mesmo preço vendidas à mesma cliente no mesmo dia
        cliente = fabricas.cliente()
        azul = fabricas.produto(codigo='1', cor='Azul', estoque=1)
        rosa = fabricas.produto(codigo='2', cor='Rosa', estoque=1)
        VendaService.criar(cliente.id, HOJE.isoformat(), 'fiado', 0, {azul.id: 1})
        VendaService.criar(cliente.id, HOJE.isoformat(), 'fiado', 0, {rosa.id: 1})
        item = {'nome': 'Fio', 'tamanho': 'P', 'preco_custo': '12.60', 'preco_venda': '25', 'quantidade': '1'}
        CompraService.registrar(HOJE.isoformat(), '', [{**item, 'codigo_marca': '181', 'cor': 'Preta'}])
        CompraService.registrar(HOJE.isoformat(), '', [{**item, 'codigo_marca': '1230', 'cor': 'Pink'}])
        self.assertIn('Nenhum registro duplicado', self.conferir())

        # Envio em dobro: a segunda compra puxa o produto e a primeira fica vazia
        dobro = {**item, 'codigo_marca': '999', 'cor': 'Nude', 'preco_custo': '30'}
        primeira = CompraService.registrar(HOJE.isoformat(), '', [dobro])
        segunda = CompraService.registrar(HOJE.isoformat(), '', [dobro])
        texto = self.conferir()
        self.assertIn('1 possível(is) duplicado(s)', texto)
        self.assertIn(f'R$ 30,00  [nº {primeira.id} e nº {segunda.id}]', texto)
