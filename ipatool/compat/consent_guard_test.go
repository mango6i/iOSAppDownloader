package appstore

import (
    "errors"
    "testing"
    "github.com/majd/ipatool/v2/pkg/http"
    "go.uber.org/mock/gomock"
    "howett.net/plist"
)

func TestManualTermsPublicPurchase(t *testing.T) {
    ctrl := gomock.NewController(t)
    c := http.NewMockClient[purchaseResult](ctrl)
    var blocked purchaseResult
    if _, err := plist.Unmarshal([]byte(purchaseTermsFixture), &blocked); err != nil { t.Fatal(err) }
    c.EXPECT().Send(gomock.Any()).Times(1).Return(http.Result[purchaseResult]{StatusCode:200,Data:blocked},nil)
    s := &appstore{purchaseClient:c, termsClient:http.NewMockClient[termsResult](ctrl), bagClient:http.NewMockClient[bagResult](ctrl)}
    if err := s.purchaseWithParams(&Account{},App{}, "fixture", PricingParameterAppStore); !errors.Is(err,errManualTerms) { t.Fatalf("expected local manual review, got %v",err) }
}
func TestManualTermsEvenDirectHelperReturnsBeforeIO(t *testing.T) {
    s := &appstore{}
    if !errors.Is(s.acceptPurchaseTerms(Account{}, ""),errManualTerms) { t.Fatal("unsafe direct helper") }
}
