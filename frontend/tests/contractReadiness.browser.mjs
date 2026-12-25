/** Saved settings must not be mistaken for a runnable extraction contract. */
export default async function verifyContractReadiness(page) {
  const origin=process.env.EXTRACTION_CONTRACT_URL;
  if(!origin) throw Error('EXTRACTION_CONTRACT_URL is required');
  const errors=[]; const onError=e=>errors.push(e.message); page.on('pageerror',onError);
  try {
    await page.goto(`${origin}/tests/fixtures/extraction-contract.html?readiness=incomplete`);
    await page.getByRole('button',{name:'Continue',exact:true}).click();
    await page.getByRole('button',{name:'Continue',exact:true}).click();
    for(const name of ['Type 1','Type 2','Type 3']) await page.getByRole('button',{name:`Save and configure matching for ${name}`,exact:true}).waitFor();
    if(await page.getByRole('button',{name:'Save and configure matching for Type 0',exact:true}).count()) throw Error('Configured matching shown as missing');
    await page.getByRole('button',{name:'Save contract',exact:true}).click();
    await page.getByText('Extraction settings saved. Setup is still incomplete.',{exact:true}).waitFor();
    if(!(await page.getByRole('dialog').isVisible())) throw Error('Incomplete save closed the editor');
    await page.screenshot({path:'/tmp/lodge-contract-readiness-incomplete.png'});
    await page.getByRole('button',{name:'Save and configure matching for Type 2',exact:true}).click();
    await page.waitForFunction(()=>window.contractTest.matchingTarget==='type_2');
    const writes=await page.evaluate(()=>window.contractTest.writes);
    if(writes.some(p=>p.metadata_json.allowed_entity_types.join(',')!=='type_0,type_1,type_2,type_3')) throw Error('Matching navigation changed saved type scope');
    await page.goto(`${origin}/tests/fixtures/extraction-contract.html?readiness=incomplete`);
    await page.getByRole('button',{name:'Continue',exact:true}).click();
    await page.getByRole('button',{name:'Continue',exact:true}).click();
    await page.evaluate(()=>{window.contractTest.readinessError=true;});
    await page.getByRole('button',{name:'Save contract',exact:true}).click();
    await page.getByText(/Settings were saved, but readiness could not be confirmed: Readiness temporarily unavailable/).waitFor();
    if(!(await page.getByRole('dialog').isVisible())) throw Error('Readiness error closed the editor');
    await page.evaluate(()=>{window.contractTest.readinessError=false;window.contractTest.incomplete=false;});
    await page.getByRole('button',{name:'Save contract',exact:true}).click();
    await page.waitForFunction(()=>window.contractTest.open===false);
    if(errors.length) throw Error(errors.join('\n'));
    return {incompleteSaveStaysOpen:true,missingMatchingTypes:3,scopePreserved:true,correctMatchingTarget:true,errorRetainsEditor:true,readySaveCloses:true};
  } finally {page.off('pageerror',onError);await page.evaluate(()=>window.contractTest?.root.unmount());}
}
