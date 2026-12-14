// Formulário do exemplo da skill fluig-teste: identifica o documento no blur (como um cadastro de
// fornecedor), consulta um dataset e avisa por texto ou toast.
function soDigitos(v) { return String(v || '').replace(/\D/g, ''); }

function cnpjValido(d) {
	if (d.length !== 14 || /^(\d)\1+$/.test(d)) { return false; }
	const dv = (base) => {
		const pesos = base.length === 12 ? [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2] : [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2];
		const s = base.split('').reduce((a, c, i) => a + Number(c) * pesos[i], 0);
		return s % 11 < 2 ? 0 : 11 - (s % 11);
	};
	const d1 = dv(d.slice(0, 12));
	return d1 === Number(d[12]) && dv(d.slice(0, 12) + d1) === Number(d[13]);
}

function identificar() {
	const doc = soDigitos($('#doc').val());
	$('#aviso').text('');
	if (doc === '') {
		FLUIGC.toast({ title: 'Atenção', message: 'Informe o CNPJ ou CPF.', type: 'warning' });
		return;
	}
	if (doc.length === 14 && !cnpjValido(doc)) {
		$('#aviso').text('Documento inválido.');
		return;
	}
	const c = DatasetFactory.createConstraint('doc', doc, doc, ConstraintType.MUST);
	const ds = DatasetFactory.getDataset('ds_fornecedor', null, [c], null);
	const linha = (ds && ds.values && ds.values[0]) || {};
	if (linha.STATUS === 'ENCONTRADO') {
		$('#tipoOperacao').val('A');
		$('#aviso').text('Fornecedor já cadastrado: ' + linha.CODIGO);
	} else {
		$('#tipoOperacao').val('I');
	}
}

$(document).ready(function () {
	$('#doc').on('blur', identificar);
});
