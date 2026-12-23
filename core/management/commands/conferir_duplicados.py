"""Lista compras, vendas e pagamentos gravados em dobro (ex.: clique duplo em Salvar).

Só lê o banco. Uso: python manage.py conferir_duplicados
"""
from django.core.management.base import BaseCommand
from django.db.models import Count

from core.models import Compra, Pagamento, Venda
from core.templatetags.filtros import moeda


def _itens(venda):
    return sorted((item.produto_id, item.quantidade) for item in venda.itens.all())


# (registros, campos que precisam ser iguais, conferência extra do par, descrição).
# Compra: lotes diferentes podem custar o mesmo (pacotes do fornecedor). No envio em dobro a
# segunda gravação "puxa" os produtos da primeira, que fica sem nenhum.
# Venda: precisa ter os mesmos produtos e quantidades.
REGRAS = [
    (Compra.objects.annotate(qtd_produtos=Count('produtos')), ('data', 'valor_total', 'observacoes'),
     lambda a, b: 0 in (a.qtd_produtos, b.qtd_produtos),
     lambda c: f"Compra de {c.data:%d/%m/%Y}, R$ {moeda(c.valor_total)}"),
    (Venda.objects.select_related('cliente').prefetch_related('itens'),
     ('cliente_id', 'data', 'total', 'forma_pagamento'),
     lambda a, b: _itens(a) == _itens(b),
     lambda v: f"Venda para {v.cliente.nome} em {v.data:%d/%m/%Y}, R$ {moeda(v.total)} ({v.get_forma_pagamento_display()})"),
    (Pagamento.objects.select_related('venda__cliente'), ('venda_id', 'data', 'valor'),
     lambda a, b: True,
     lambda p: f"Pagamento de {p.venda.cliente.nome} em {p.data:%d/%m/%Y}, R$ {moeda(p.valor)}"),
]


def suspeitos():
    """[(descrição, id1, id2)] de registros seguidos (ids vizinhos) iguais."""
    achados = []
    for queryset, campos, mesmo_conteudo, descrever in REGRAS:
        registros = list(queryset.order_by('id'))
        for anterior, atual in zip(registros, registros[1:]):
            if all(getattr(anterior, c) == getattr(atual, c) for c in campos) and mesmo_conteudo(anterior, atual):
                achados.append((descrever(atual), anterior.id, atual.id))
    return achados


class Command(BaseCommand):
    help = 'Lista compras, vendas e pagamentos que parecem ter sido gravados duas vezes (só leitura).'

    def handle(self, *args, **options):
        achados = suspeitos()
        if not achados:
            self.stdout.write(self.style.SUCCESS('Nenhum registro duplicado encontrado.'))
            return
        self.stdout.write(self.style.WARNING(f'{len(achados)} possível(is) duplicado(s):'))
        for descricao, id1, id2 in achados:
            self.stdout.write(f'  - {descricao}  [nº {id1} e nº {id2}]')
        self.stdout.write('Confira se foram mesmo registrados duas vezes antes de excluir algum.')
